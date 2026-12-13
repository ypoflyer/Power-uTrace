"""USB meter v0.1 framing reference. No serial I/O or device state machine."""
from dataclasses import dataclass
import struct

VERSION=1
MAX_PAYLOAD=1024
MAX_CONTROL_PAYLOAD=256
HEADER=struct.Struct('<BBHIHHHH')
MAX_RAW=HEADER.size+MAX_PAYLOAD+2
MAX_ENCODED=MAX_RAW+MAX_RAW//254+1


class ProtocolError(ValueError):
    pass


def crc16(data:bytes)->int:
    """CRC-16/IBM-3740, also called CCITT-FALSE; check=0x29B1."""
    crc=0xffff
    for byte in data:
        crc^=byte<<8
        for _ in range(8):
            crc=((crc<<1)^0x1021)&0xffff if crc&0x8000 else (crc<<1)&0xffff
    return crc


def cobs_encode(data:bytes)->bytes:
    out=bytearray([0]);code_index=0;code=1
    for byte in data:
        if byte==0:
            out[code_index]=code;code_index=len(out);out.append(0);code=1
        else:
            out.append(byte);code+=1
            if code==0xff:
                out[code_index]=code;code_index=len(out);out.append(0);code=1
    out[code_index]=code
    return bytes(out)


def cobs_decode(encoded:bytes)->bytes:
    if not encoded or 0 in encoded:
        raise ProtocolError('invalid COBS word')
    out=bytearray();index=0
    while index<len(encoded):
        code=encoded[index];index+=1
        end=index+code-1
        if end>len(encoded):raise ProtocolError('truncated COBS block')
        out.extend(encoded[index:end]);index=end
        if code!=0xff and index<len(encoded):out.append(0)
    return bytes(out)


@dataclass(frozen=True)
class Frame:
    kind:int
    opcode:int
    session_id:int
    seq:int
    payload:bytes=b''
    status:int=0
    version:int=VERSION
    flags:int=0


def encode_frame(frame:Frame)->bytes:
    if frame.version!=VERSION or frame.flags!=0 or frame.kind not in (1,2,3,4):
        raise ProtocolError('invalid header values')
    if len(frame.payload)>MAX_PAYLOAD:raise ProtocolError('payload too long')
    if frame.kind in (1,2) and len(frame.payload)>MAX_CONTROL_PAYLOAD:
        raise ProtocolError('control payload too long')
    if frame.kind!=2 and frame.status!=0:raise ProtocolError('status only valid in responses')
    try:
        raw=HEADER.pack(frame.version,frame.kind,frame.opcode,frame.session_id,frame.seq,frame.status,len(frame.payload),frame.flags)+bytes(frame.payload)
    except struct.error as exc:raise ProtocolError('header field out of range') from exc
    raw+=struct.pack('<H',crc16(raw))
    return cobs_encode(raw)+b'\0'


def decode_word(encoded:bytes)->Frame:
    """Decode one COBS word WITHOUT its terminating zero."""
    if len(encoded)>MAX_ENCODED:raise ProtocolError('encoded frame too long')
    raw=cobs_decode(encoded)
    if not HEADER.size+2<=len(raw)<=MAX_RAW:raise ProtocolError('invalid raw length')
    if crc16(raw[:-2])!=int.from_bytes(raw[-2:],'little'):raise ProtocolError('CRC mismatch')
    version,kind,opcode,sid,seq,status,length,flags=HEADER.unpack_from(raw)
    if version!=VERSION or kind not in (1,2,3,4) or flags!=0:raise ProtocolError('unsupported header')
    if len(raw)!=HEADER.size+length+2:raise ProtocolError('payload length mismatch')
    if kind in (1,2) and length>MAX_CONTROL_PAYLOAD:raise ProtocolError('control payload too long')
    if kind!=2 and status!=0:raise ProtocolError('invalid status')
    return Frame(kind,opcode,sid,seq,raw[HEADER.size:-2],status,version,flags)


class StreamDecoder:
    """Bounded decoder supporting split/concatenated packets and resynchronization."""
    def __init__(self,max_encoded=MAX_ENCODED):
        if not 1<=max_encoded<=MAX_ENCODED:raise ValueError('invalid receive bound')
        self.max_encoded=max_encoded;self.buffer=bytearray();self.discard=False
        self.bad_frames=0;self.oversize_frames=0

    def feed(self,data:bytes)->list[Frame]:
        frames=[]
        for byte in data:
            if byte==0:
                if self.discard:self.discard=False
                elif self.buffer:
                    try:frames.append(decode_word(bytes(self.buffer)))
                    except ProtocolError:self.bad_frames+=1
                self.buffer.clear()
            elif not self.discard:
                if len(self.buffer)>=self.max_encoded:
                    self.buffer.clear();self.discard=True;self.oversize_frames+=1
                else:self.buffer.append(byte)
        return frames

    def reset_partial(self):
        """Call when a port/session is closed; do not carry partial bytes to a new port."""
        self.buffer.clear();self.discard=False


def validate_data_payload(frame:Frame)->None:
    """Illustrate mandatory record bounds; command semantics remain application code."""
    if frame.kind!=3:raise ProtocolError('not a DATA frame')
    p=frame.payload
    if frame.opcode==0x8001:
        if len(p)<32:raise ProtocolError('short RAW header')
        sid,count=struct.unpack_from('<HH',p)
        if sid!=1 or not 1<=count<=128 or len(p)!=32+6*count:raise ProtocolError('RAW count/length')
        if struct.unpack_from('<I',p,28)[0]==0:raise ProtocolError('zero sample period')
        for i in range(count):
            ai,av,r,q=struct.unpack_from('<HHBB',p,32+6*i)
            if ai>4095 or av>4095 or r not in (0,1,2,3,255):raise ProtocolError('RAW record out of range')
    elif frame.opcode==0x8002:
        if len(p)<16:raise ProtocolError('short MEAS header')
        sid,count=struct.unpack_from('<HH',p)
        if sid!=2 or not 1<=count<=16 or len(p)!=16+32*count:raise ProtocolError('MEAS count/length')
    elif frame.opcode==0x8003:
        if len(p)!=120:raise ProtocolError('SUMMARY length')
    else:raise ProtocolError('unknown DATA opcode')
