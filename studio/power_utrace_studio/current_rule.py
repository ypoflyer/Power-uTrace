"""Wire format and storage for device-side current cutoff tests."""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
from uuid import uuid4

FEATURE_CURRENT_RULE = 0x800
RULE_IDLE, RULE_ARMED, RULE_TRIGGERED, RULE_STOPPED = range(4)


@dataclass(frozen=True)
class RuleResult:
    state: int
    voltage_uV: int
    threshold_nA: int
    current_nA: int
    sample_us: int
    cutoff_us: int

    @classmethod
    def parse(cls, payload):
        if len(payload) != 32 or payload[0] > RULE_STOPPED:
            raise ValueError('Invalid current cutoff rule response')
        result = cls(*struct.unpack('<B3xIIiQQ', payload))
        if result.state == RULE_TRIGGERED and not (
                0 < result.sample_us <= result.cutoff_us and result.current_nA > result.threshold_nA):
            raise ValueError('Invalid trigger timestamps or current')
        return result


def save_trigger(directory, info, result):
    now = datetime.now(timezone.utc)
    directory = Path(directory) / 'TriggerTests'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'trigger_{now:%Y%m%dT%H%M%S}_{uuid4().hex[:8]}.json'
    temporary = path.with_suffix('.tmp')
    data = {'format': 'Power-uTrace current trigger 1', 'device_uid': info.uid,
            'firmware': info.firmware, 'received_utc': now.isoformat(),
            'voltage_setpoint_uV': result.voltage_uV, 'threshold_nA': result.threshold_nA,
            'trigger_current_nA': result.current_nA, 'trigger_device_us': result.sample_us,
            'cutoff_device_us': result.cutoff_us}
    with temporary.open('x', encoding='utf-8') as file:
        json.dump(data, file, indent=2)
        file.write('\n')
    temporary.replace(path)
    return path
