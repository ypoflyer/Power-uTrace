cmake_minimum_required(VERSION 3.20)
list(APPEND PICO_BOARD_HEADER_DIRS "${CMAKE_CURRENT_LIST_DIR}/boards")
set(PICO_BOARD power_utrace_senior CACHE STRING "RP2040 Senior Debug/LA board")
set(PICO_NO_PICOTOOL 1)
set(PICO_SDK_PATH "$ENV{PICO_SDK_PATH}" CACHE PATH "Raspberry Pi Pico SDK")
include("${PICO_SDK_PATH}/external/pico_sdk_import.cmake")
project(power_utrace_extension C CXX ASM)
set(CMAKE_C_STANDARD 11)
pico_sdk_init()

set(EXT_USB_VID 0xCAFE CACHE STRING "Development USB vendor ID")
set(EXT_USB_PID 0x4002 CACHE STRING "Development USB product ID")
set(CMSIS_DAP_PATH "$ENV{CMSIS_DAP_PATH}" CACHE PATH "Arm CMSIS-DAP v2.1.2 checkout")
set(CMSIS_CORE_PATH "$ENV{CMSIS_CORE_PATH}" CACHE PATH "CMSIS/Core/Include directory")
set(DAP "${CMSIS_DAP_PATH}/Firmware")
if(NOT EXISTS "${DAP}/Source/DAP.c" OR NOT EXISTS "${CMSIS_CORE_PATH}/cmsis_compiler.h")
    message(FATAL_ERROR "Set CMSIS_DAP_PATH and CMSIS_CORE_PATH as described in README.md")
endif()
find_package(Python3 REQUIRED COMPONENTS Interpreter)

add_executable(power_utrace_extension src/main.c src/logic.c src/probe.c src/swo.c
    src/usb.c src/dap_transport.c src/logic_protocol.c
    "${DAP}/Source/DAP.c" "${DAP}/Source/SW_DP.c" "${DAP}/Source/DAP_vendor.c")
pico_generate_pio_header(power_utrace_extension ${CMAKE_CURRENT_SOURCE_DIR}/src/swo_rx.pio)
target_include_directories(power_utrace_extension PRIVATE src "${DAP}/Include" "${CMSIS_CORE_PATH}")
target_compile_definitions(power_utrace_extension PRIVATE
    EXT_USB_VID=${EXT_USB_VID} EXT_USB_PID=${EXT_USB_PID})
target_link_libraries(power_utrace_extension PRIVATE pico_stdlib pico_unique_id pico_bootrom
    hardware_adc hardware_clocks hardware_dma hardware_pio hardware_irq
    hardware_watchdog tinyusb_device)
target_compile_options(power_utrace_extension PRIVATE -Wall -Wextra)
set_property(TARGET power_utrace_extension PROPERTY LINKER_LANGUAGE C)
pico_enable_stdio_usb(power_utrace_extension 0)
pico_enable_stdio_uart(power_utrace_extension 0)
pico_add_extra_outputs(power_utrace_extension)
set_property(TARGET power_utrace_extension APPEND PROPERTY LINK_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/tools/uf2.py")
add_custom_command(TARGET power_utrace_extension POST_BUILD
    BYPRODUCTS "${CMAKE_CURRENT_BINARY_DIR}/power_utrace_extension.uf2"
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tools/uf2.py"
        "$<TARGET_FILE_DIR:power_utrace_extension>/power_utrace_extension.bin"
        "$<TARGET_FILE_DIR:power_utrace_extension>/power_utrace_extension.uf2"
    VERBATIM)
