**_Community project: open3e on ESP32-S3_** — [open3e-esp32](https://github.com/boonkerz/open3e-esp32) is a standalone firmware for the Waveshare ESP32-S3-RS485-CAN board that reads E3 devices directly from the CAN bus and publishes to MQTT, without a Raspberry Pi. Codecs and data point database are ported from open3e. See the [project wiki](https://github.com/boonkerz/open3e-esp32/blob/main/docs/open3e-wiki.md) for details.

**_New: option `-dev` removed (V0.10.0)_** — the outdated device lists behind `-dev` are gone. Run `open3e_depictSystem` once instead, open3e then uses the `devices.json` it creates. See the [changelog](#0100-2026-12-23) for details.

**_New: USB-CAN adapters with slcan firmware_** — open3e can now use adapters such as the CANable directly on their serial port, e.g. `-c /dev/ttyACM0`, without SocketCAN. See [USB-CAN adapter on a serial port (slcan)](#usb-can-adapter-on-a-serial-port-slcan) for details.

**_New: bus guard_** — open3e now watches the CAN bus for commissioning, software updates and other critical UDS traffic of other testers and holds its own requests for 10 minutes after it. This matters especially on the internal CAN bus. See [Using the internal CAN bus](#using-the-internal-can-bus) and [Bus guard](#bus-guard) for details.

<BR>

# Open3E interface

* Connects E3 'OneBase' device through CAN UDS or doip
* Read data points
* Listen to commands on mqtt
* Write data points in raw and json data format
* Experimental write support for service 77

# Smart Home Integrations and Add Ons

The following integrations and add ons are available to use open3e functionality within smart home applications:
* **HomeAssistant Integration**: Automatically connects to the Open3e server and handles automatic device/integration/entity setup based on configuration sent by Open3e. Data is then automatically refreshed. Refer to https://github.com/MojoOli/open3e-ha and https://github.com/open3e/open3e/wiki/090-Homeassistant
* **HomeAssistant Add-On**: If you have your CAN Adapter attached to the device which is running HomeAssistant you can run this Add-on to read the data from CAN. It is working good together with the HomeAssistant Integration mentioned above. Refer to https://github.com/flecke-m/ha-addons/tree/main/open3e Please note the HomeAssistant dependency that the Add-On only works with HAOS and Supervised installations see: https://www.home-assistant.io/installation/
* **Adapter for ioBroker**: Adapter ioBroker.e3oncan is based on open3e and completely replaces open3e. Thus, no installation of open3e is needed when using the adapter. Refer to https://github.com/MyHomeMyData/ioBroker.e3oncan and https://github.com/open3e/open3e/wiki/095-ioBroker-Adapter
* Open3E is also available for **docker** environment. Refer to https://hub.docker.com/u/fleckem
* Using **Smart Grid Ready Function** of Vitocal 250: Refer to https://github.com/open3e/open3e/wiki/099-%C3%9Cber-openE3-hinaus-%E2%80%90-Smart-Grid-Ready

You created your own extension based on open3e? Great! Please let us know! Just add a new [discission topic](https://github.com/open3e/open3e/discussions).

# Installation
There is a [Video Tutorial](https://youtu.be/u_fkwtIARug) (German languge) available from CRYDTEAM - thank you very much for it! Find the according web site [here](https://crydteam.de/2025/04/27/viessmann-vx3-in-homeassistant/). The final 1/3 is related to Home Assistant, but the first part shows the complete installation process of open3e and hardware very vividly.

For a **detailed step-by-step installation guide** (German language) see [Wiki, chapt. 030](https://github.com/open3e/open3e/wiki/030-Installation-und-Inbetriebnahme-von-open3E).

<br>

For a fresh Raspberry PI install git, python3 and python-pip first:

    sudo apt install git python3 python3-pip  

Optional, but highly recommended is creating a virtual environment before the installation. Basic instructions, see here: https://packaging.python.org/en/latest/guides/installing-using-pip-and-virtual-environments/#create-and-use-virtual-environments

Now install the latest version of open3e via

    pip install git+https://github.com/open3e/open3e.git

or for the develop branch

    pip install git+https://github.com/open3e/open3e.git@develop

This will install open3e along with all dependencies.

If you get the error "error: externally-managed-environment" you could add *--break-system-packages* to the previous command, but better install using a virtual environment - venv<br>
(please see: https://stackoverflow.com/questions/75608323/how-do-i-solve-error-externally-managed-environment-every-time-i-use-pip-3)  

## Update/upgrade to latest Version (later)
Please see Wiki
https://github.com/open3e/open3e/wiki/030-Installation-und-Inbetriebnahme-von-open3E#open3e-aktualisieren 

# Setup CAN Bus
    sudo ip link set can0 up type can bitrate 250000

## USB-CAN adapter on a serial port (slcan)
Without SocketCAN, e.g. on BSD, macOS or Windows, or without `ip link` setup on Linux, open3e can use a USB-CAN adapter with slcan firmware, e.g. a CANable or CANable 2.0, directly on its serial port. Give the port with `-c`, open3e sets 250 kbit/s itself:

    pip install pyserial
    open3e -c /dev/ttyACM0 -r 268 -v        # Linux
    open3e -c /dev/cuaU1 -r 268 -v          # OpenBSD, port of ucomN
    open3e -c COM3 -r 268 -v                # Windows

`-c` takes `[interface:]channel`: a name like `can0` is SocketCAN as before, a path starting with `/dev/` or `COMn` is slcan, and any other [python-can interface](https://python-can.readthedocs.io/en/stable/interfaces.html) can be named explicitly, e.g. `-c slcan:/dev/ttyUSB0` or `-c gs_usb:0`. This works for `open3e`, `open3e_depictSystem`, `open3e_depictSysDev` and `open3e_topology`. open3e shares a serial port between all ECU connections and the bus guard of one process and locks it, so only one open3e process can use an adapter at a time: a second one stops with "in use by another process". Use e.g. one listener instead of several cron jobs.

# Using the internal CAN bus
Most E3 devices answer UDS requests on the external CAN bus. Some devices of the new generation, e.g. Vitocal 200-A ie, answer only on the internal CAN bus (connector 72 at Vitocal 200-A ie). Please be aware of the following before connecting open3e to an internal bus:

* On the internal bus, the device's own controller uses UDS as well, e.g. to configure, reset or update other units like the outdoor unit during commissioning and software updates.
* A UDS request does not carry the address of the sender. A unit cannot tell a request of open3e from a request of its own controller. If both send at the same time, open3e may disturb such a process. Refer to [discussion #413](https://github.com/open3e/open3e/discussions/413).

open3e detects such situations and stops sending, refer to [Bus guard](#bus-guard). However, the guard cannot see the first foreign message coming, so we still recommend:
* Stop open3e and all other CAN clients before commissioning, service work or a software update of the device.
* Use listener mode (option `-l`) instead of single command line calls. It watches the bus all the time.
* Read data points only. Do not write data points on the internal bus.
* Read from the main controller (0x680) only and avoid requests to other units, especially the outdoor unit.
* Use long poll cycles.

As for open3e in general, there is no warranty (refer to the [license](LICENSE)). Please weigh the risks described above before using the internal bus. For more details and how to help us analyze the traffic of these devices, refer to the [wiki](https://github.com/open3e/open3e/wiki/037-Interner-CAN-Bus-%E2%80%90-Hinweise-und-Mitschnitte).

# Bus guard
open3e watches the CAN bus for diagnostic messages (UDS) of other testers, e.g. the device's own controller. It is active for all tools using CAN (`open3e`, `open3e_depictSystem`, `open3e_depictSysDev`, `open3e_topology`) and switched on by default. With DoIP there is no guard.

* **Critical services:** If another tester changes the diagnostic session, resets a unit, starts a routine or downloads data (UDS services 0x10, 0x11, 0x31, 0x34-0x37), open3e sends nothing for 10 minutes after the last such message.
* **Ordinary requests:** If another tester just read or wrote data of the same unit, open3e waits for a gap of 150 ms (at most 1.5 s) before its next request to that unit. Only there do two testers share CAN identifiers, as a unit replies to every tester on the same identifier. Traffic to other units, e.g. Viessmann's own service 0x77 on the internal bus, does not delay open3e (refer to discussion #393).
* **Before sending:** `open3e_depictSystem` and `open3e_depictSysDev` watch the bus for 10 s before scanning, listener mode and `open3e_topology` for 2 s, single command line calls for 150 ms.

What happens during a hold:
* **Command line:** nothing is sent, a message is shown and the exit code is 2. With option `-t`, cycles are skipped until the hold ends.
* **Listener mode:** cyclic reads are skipped. Commands are not executed and reported on topic `<topic>/ERR`. Writes are never deferred.
* **depictSystem, depictSysDev, topology:** the scan stops, no files are written. Existing files are kept. Run it again when commissioning or the update is finished.

In listener mode, the state of the guard is published on topic `<topic>/busguard` (retained) on every change and every 60 s, e.g.

    {"state": "hold", "enabled": true, "id": "0x69C", "sid": "0x76", "since": 1796211012.9, "last": 1796211012.9, "until": 1796211612.9, "remaining": 600, ...}

A hold is shared between all open3e processes on the same host via a status file `/tmp/open3e-busguard-<interface>.json`. With Docker, processes in different containers do not share `/tmp`. Set environment variable `OPEN3E_BUSGUARD_DIR` (or option `--guard-dir`) to a folder mounted into all containers. If you change the hold with `--guard-hold`, use the same value in all containers: the status file holds the time of the last critical frame, each process applies its own hold. Messages of the guard show times in the container's time zone, usually UTC. Set e.g. `TZ=Europe/Berlin` or mount `/etc/localtime` to see local time.

Options (all tools):

    --busguard on|off       switch the guard on (default) or off
    --guard-dir DIR         directory of the status file (default: $OPEN3E_BUSGUARD_DIR or /tmp)

Options of `open3e`, `open3e_depictSystem` and `open3e_depictSysDev`:

    --guard-hold MIN        minutes without sending after the last critical message (default: 10)

Option of `open3e`:

    --guard-release         end a running hold, e.g. when commissioning is finished

Option of `open3e_depictSystem`, `open3e_depictSysDev` and `open3e_topology`:

    --guard-observe S       seconds to watch the bus before sending

In listener mode, a hold is ended by the command `{"mode": "busguard-release"}`. A new critical message starts the next hold.

# Depict System
In advance of first time starting the client and after every firmware update, run 
    
    open3e_depictSystem -s
    
to scan the system and generate devices.json and Open3Edatapoints_6yz.py files.<br>
Use `open3e` with cmd line argument `-cnfg devices.json` afterwards.<br>
Pls. make sure to use same working directory for `open3e` as used for running `open3e_depictSystem`.<br>
By using the optional switch `-s` data files for simulation get created. 

To refer to a specific device, you have to use "complex addressing mode", e.g. to read dids 268 and 269 of device 0x680 use `-cnfg devices.json -r 0x680.268,0x680.269`.

It's possible to change naming of devices by editing `devices.json`:
When you change `"0x680": {` to `"vitocal": {` you can use read commands like `-r vitocal.268,vitocal.269`.
New naming will also be used for paramter `{device}`within MQTT topics (see below).

Further information is available [here](https://github.com/open3e/open3e/wiki/032-Command-Line-Arguments).

The depicting scans take several minutes (usually 10..20) - please be patient!

Infos about data points are available [here](https://github.com/open3e/open3e/blob/dids_to_markdown/src/open3e/Open3Edatapoints.md).

# Usage

For more detailed description of the command line arguments see also the [according section](https://github.com/open3e/open3e/wiki/032-Command-Line-Arguments) in the Wiki.

    usage: open3e [-h] [@argsfile] [-c CAN] [-d DOIP] [-a] [-r READ] [-raw] [-w WRITE] [-f77] [-t TIMESTEP] [-m MQTT] [-mfstr MQTTFORMATSTRING] [-muser MQTTUSER:PASSW] [-mcid mqtt-client-id] [-j] [-v] [-l CMND-TOPIC] [-tx ECUADDR] [-cnfg DEVICES.JSON]

    options:
    -h, --help              show this help message and exit
    -c CAN, --can CAN       use can device, e.g. can0. `-c can0` is default, can be omitted.
                            USB-CAN adapter with slcan firmware: serial port, e.g. `-c /dev/ttyACM0`, refer to [USB-CAN adapter on a serial port](#usb-can-adapter-on-a-serial-port-slcan)
    -d DOIP, --doip DOIP    use doip access, e.g. 192.168.1.1
    -a, --scanall           dump all dids
    -r READ, --read READ    read did, e.g. 257,258
    -raw, --raw             return raw data for all dids
    -w WRITE, --write WRITE
                            write did, e.g. `-w 396=D601 -raw` 
    -f77, --forcesid77      force the use of serive 0x77 for writing of a did
    -t TIMESTEP, --timestep TIMESTEP (seconds)
                            read continuous with delay in s
    -m MQTT, --mqtt MQTT  publish to server, e.g. 192.168.0.1:1883:TOPICNAME
    -mfstr MQTTFORMATSTRING, --mqttformatstring MQTTFORMATSTRING
                            mqtt formatstring e.g. {ecuAddr:03X}_{device}_{didNumber:04d}_{didName}
    -muser MQTTUSER:PASSW, --mqttuser MQTTUSER:PASSW
                            mqtt username:password
    -mcid MQTT-CLENT-ID, --mqttclientid MQTT-CLENT-ID
                            set mqtt client id of open3e
    -tx ECUADDR, --ecuaddr ECUADDR
                            sets the default ECU Address different from 0x680
    -cnfg DEVICES.JSON, --config DEVICES.JSON 
                            use multi-ECU configuration file. `-cnfg devices.json` created by Open3E_depictSystem is default, can be omitted.
    -j, --json              send JSON structure via MQTT
    -J, --jsonout           print the results of each read pass (-r) as one JSON list to stdout,
                            e.g. `[{"ecu": "vcal", "did": 268, "id": "FlowTemperatureSensor", "value": {...}}]`
                            With -t one list per pass (JSON Lines). A failed read is an entry with
                            `"id": "ERR/<ecu>.<did>"` and the error text as value.
    -v, --verbose           verbose info
    -l, --listen            mqtt topic to listen for commands, e.g. `open3e/cmnd`
    @argsfile               use arguments given in a file. Seperate line for each argument. No linebreak after final entry. 

The option `-dev` was removed in V0.10.0. Run `open3e_depictSystem` once instead, open3e then uses the `devices.json` it creates.

Since V0.4.0 `-cnfg devices.json` is default and does not need to get specified.

Since V0.5.0 all data point codecs definitions are checked for correct length values. If you get an assert error please check you customer specific data point codec definitions!

<br>

**IMPORTANT: When addressing sub-items of data points, ALWAYS use `ecu.did.sub` format (including ecu!)**
otherwise intended `did.sub` will get interpreted as `ecu.did` and cause unintended access or failure!

**For details regarding the different ways of addressing data points (complex, named) [refer to the Wiki](https://github.com/open3e/open3e/wiki/032-Command-Line-Arguments#komplexe-adressierung)**

**Remark: Do not start more than one instance of open3e!** Doing so, could lead to conflicts on CAN bus causing open3e to stop with errors.
If you want to read several lists of data points with diffetent time schedules or you want to read and write data points in parallel, pls. use listener mode of open3e (see below). It's possible to add a read command when starting the listener mode.

**_regarding the following examples: Please be aware of that not all data points exist with every device._**

# Read DIDs

    open3e -c can0 -cnfg devices.json -r 268 -v
    268 FlowTempSensor 27.2

    open3e -c can0 -cnfg dev -r 318 -v
    318 WaterPressureSensor 1.8 

    open3e -c can0 -r 377 -v
    377 IdentNumber 7XXXXXXXXXXXXX 

    open3e -r 1043 -v
    1043 FlowMeterSensor 2412.0 

    open3e -r 1664 -v
    1664 ElectricalEnergyStorageStateOfCharge 44 

    open3e @myargs
        with content of file myargs:
        -c
        can0
        -cnfg
        devices.jsom
        -r
        1664
        -v
    
    open3e -r 424 -v
    0x680 424 MixerOneCircuitRoomTemperatureSetpoint {"Comfort": 23.0, "Standard": 21.0, "Reduced": 15.0, "Increased": 0.0, "Duration": 0}
    
    open3e -r MixerOneCircuitRoomTemperatureSetpoint
    {"Comfort": 23.0, "Standard": 21.0, "Reduced": 15.0, "Increased": 0.0, "Duration": 0}

    open3e -r 0x680.MixerOneCircuitRoomTemperatureSetpoint.Comfort
    22.0


# Interval Readout
    open3e -r 1043 -t 1
    2412.0
    2413.0
    2411.0
    2412.0
    ...
  

# Write DID
(more details [on Wiki](https://github.com/open3e/open3e/wiki/032-Command-Line-Arguments#lesen--schreiben-per-kommandozeile))
## Using raw data format
    open3e -raw -w 396=D601
    -> sets domestic hot water setpoint to 47degC

## Using encoder data format     
    open3e -w 396=47.5

    open3e -w TimeSettingSource=NetworkTimeProtocol

    open3e -w 0x680.MixerOneCircuitRoomTemperatureSetpoint.Comfort=23

    open3e -w 0x680.ExternalDomesticHotWaterTargetOperationMode.Mode=1

## Using json data format
**Remark on using JSON data format:** In open3e the order of the data elements is relevant. E.g. passing `{"Mode": 1, "State": 0}` will work for DID 538, passing `{"State": 0, "Mode": 1}` will not. We recommend first reading a data point in JSON format and then using the result as a template to create the write access command.

    open3e -j -w 396=47.5
    -> sets domestic hot water setpoint to 47.5degC

    open3e -j -w 538='{"Mode": 1, "State": 0}'
    -> sets ExternalDomesticHotWaterTargetOperationMode.Mode to 1 and .State to 0
    -> Use -j -r to read data point in json format as template for writing. Always provide valid and complete json data for writing, enclosed in single quotes.
 
    open3e -j -w 0x6a1.2214='{"DischargeLimit": 20.0, "Unknown": 0.0}'
    -> sets BackupBoxConfiguration.DischargeLimit to 20% on VX3 on ECU-address 0x6a1

## Using complex addressing

    open3e -w 0x6a1.BackupBoxConfiguration.DischargeLimit=20.0
    -> sets BackupBoxConfiguration.DischargeLimit to 20% on VX3 on ECU-address 0x6a1

## Extended writing service (internal can bus only, experimental)
In case of a "negative response" code when writing data, you may try to use the command line option -f77. However, this is experimental. Always verify the result!

# Publish data points to mqtt
    open3e -r 268,269,271,274,318,1043 -m 192.168.0.5:1883:open3e -t 1
    -> will periodically scan data points and publish data to broker 192.168.0.5 

    open3e -r 268,269,271,274,318,1043 -m 192.168.0.5:1883:open3e -t 1 -mfstr "{didNumber}_{didName}"
    -> will publish with custom identifier format: e.g. open3e/268_FlowTemperatureSensor 

On connect to the broker, open3e publishes `online` on topic `<topic>/LWT` and its version on topic `<topic>/version`, e.g. `0.9.0 (3748a36)`, both retained. When open3e stops, `<topic>/LWT` changes to `offline`. The version helps integrations to detect changed structures of data points.

# Listener mode
    open3e -m localhost:1883:open3e -mfstr "{didNumber}_{didName}" -l open3e/cmnd
    
    will listen for commands on topic open3e/cmnd with payload in json format:
    {"mode":"read"|"read-json"|"read-raw"|"read-pure"|"read-all"|"read-all-json"|"write"|"write-raw"|"write-sid77"|"write-raw-sid77"|"system"|"busguard-release", "data":[list of data], "addr":"ECU_addr"}
    rem: "addr" is optional, otherwise default ECU address used
    
    open3e -m localhost:1883:open3e -mfstr "{didNumber}_{didName}" -l open3e/cmnd -r 0x6a1.1603,0x6a1.1831 -t 15 -m localhost:1883:open3e

    will listen for commands on topic open3e/cmnd and read & publish dids 1603 and 1831 of device 0x6a1 every 15 seconds

    Examples for commands sent via mqtt:

    to read dids 271 and 274:
    {"mode": "read", "data":[271,274]}
    
    to read dids 265 and 266 as JSON-objects (even w/o option -json):
    {"mode": "read-json", "data":[265,266]}
    
    it's possible to use complex addressing mode:
    {"mode": "read-json", "data":[256,257,396,"0x6a1.[257,259,261]","0x6a1.256.BusType"]}
    IMPORTANT REMARK: Quotes must be used for complex addressing. The ECU-address must be specified in Python hex format (leading 0x), e.g. 0x680

    to read dids 265 and 266 as raw data (even w/o option -raw):
    {"mode": "read-raw", "data":[265,266]}
    
    to write value of 21.5 to did 395 and value of 45.0 to did 396 (Use a list of tuples to write data):
    {"mode": "write", "data":[[395,21.5],[396,45.0]]}

    to write a discharge limit of 20% to did 2214 (BackupBoxConfiguration) to VX3 on ECU address 0x6a1 as json object:
    {"mode":"write", "data":[[2214,{"DischargeLimit": 20.0, "Unknown": 0.0}]], "addr":"0x6a1"}

    doing the same thing using Sub-DID addressing:
    {"mode":"write", "data":[["2214.DischargeLimit",20.0]], "addr":"0x6a1"}

    doing the same thing again using complex addressing:
    {"mode":"write", "data":[["0x6a1.2214.DischargeLimit",20.0]]}

    to write value of 45.0 to did 396 using service 0x77 (internal can bus only, experimental):
    {"mode": "write-sid77", "data":[[396,45.0]]}

    to write value of 45.0 to did 396 in raw data format using service 0x77 (internal can bus only, experimental):
    {"mode": "write-raw-sid77", "data":[[396,"C201"]]}

    to set frost protect threshold to -9°C in complex did
    (A6FF lsb..msb -> 0xFFA6 -> -90 -> -9.0°C; Byte 0 unchanged):
    {"mode": "write-raw", "data":[[2855,"01A6FF"]]}

    to set frost protect threshold and eco function threshold to -9°C (complex dids):
    {"mode": "write-raw", "data":[[2855,"01A6FF"],[2426,"01A6FF000A00"]]}

    to request system information which is then published on the system topic, e.g. open3e/system, as json:
    {"mode": "system"}

    to end a hold of the bus guard (refer to section Bus guard), the state is published on e.g. open3e/busguard:
    {"mode": "busguard-release"}

 
    Option -m is mandatory for this mode.
    Options -r, -t, -j, -v may be used in parallel.

# Convert list of data points to json format
Use
```
open3e_dids2json
```
to convert common list of data points (Open3Edatapoints.py, Open3EdatapointsVariants.py) to json format.
This tool converts data points for use in the ioBroker adapter ioBroker.e3oncan. It is not used by open3e.

# Convert list of data points to markdown format
Use
```
open3e_dids2md -h
```
to see the options for creating your own list of data points. Use a viewer for markdown format to view it.

**Hint**: Choose a viewer supporting mouser-over feature of markdown.

# Bus Topology Analysis

Use `open3e_topology` to read the E3 CAN bus topology from all known devices and
produce a structured summary. The command requires a `devices.json` file as
generated by `open3e_depictSystem`.

It reads two categories of data points from each device:

* **DID 256** (`BusIdentification`) — device identity, always present on any UDS-accessible E3 device
* **DIDs 954, 1286–1289** (`BusTopologyMatrix*`) — the device's internal topology map (only DIDs with a proper codec are read; raw-only DIDs are skipped automatically)

The result shows all UDS-accessible devices and the full internal bus topology
with deduplication across multiple reporting devices. Devices reachable via UDS
are marked with a **UDS** badge in the HTML output.

## Usage

    open3e_topology [-h] (-c IFACE | -d IP) -devices FILE [-o STEM] [--json] [-v]

    options:
      -c IFACE, --can IFACE   CAN interface, e.g. can0, or a USB-CAN adapter with slcan firmware, e.g. /dev/ttyACM0
      -d IP, --doip IP        DoIP IP address, e.g. 192.168.1.1
      -devices FILE           Path to devices.json (required)
      -o STEM                 Write STEM.json and STEM.html
      --json                  Print JSON to stdout instead of text table
      -v, --verbose           Show progress during data collection

## Examples

Print a text table to the terminal:

    open3e_topology -c can0 -devices devices.json

Write JSON and HTML report files:

    open3e_topology -c can0 -devices devices.json -o topology

Print JSON for use in scripts or further processing:

    open3e_topology -c can0 -devices devices.json --json | jq .udsDevices

Write report files and show progress:

    open3e_topology -c can0 -devices devices.json -o topology -v

## Output

| Format | How to get it |
|---|---|
| Text table | stdout by default |
| JSON | `--json` (stdout) or `-o STEM` → `STEM.json` |
| HTML page | `-o STEM` → `STEM.html` |

The HTML page is self-contained with colour-coded bus types and UDS badges.
The JSON `scanTime` is stored in ISO 8601 UTC; the HTML page displays it in
the host system's local time and locale format.

# For developers

If you want to work on the codebase you can clone the repository and work in "editable" mode as follows. The editable mode allows you to modify and test changes in the source code without the need of a re-installation.

    git clone https://github.com/open3e/open3e.git  
    cd open3e
    pip install --editable ".[dev]"

**Hint: If you get an error like "A "pyproject.toml" file was found, but editable mode currently requires a setup.py based build." you are running an old pip version. Editable mode requires pip version >= 21.1.**

# Changelog

### 0.11.1 (2026-12-30)
* **Breaking change: output format of DIDs 451, 1587, 1588 and 1589.** They are decoded now instead of hex strings. Users evaluating or writing these DIDs via MQTT or Home Assistant have to adapt, writing a hex string needs `-raw` now:
  * DID 451 `ExternalAlternatingCurrentPowerSetpoint`: `ActivePower` in W (positive: discharge, negative: charge) and `Unknown` (2 bytes, write `0000`)
  * DID 1587 `ExternalAlternatingCurrentPowerSetpointMetaData`: `Minimum` and `Maximum` in W, permitted range for 451
  * DID 1588 `AlternatingCurrentPowerSetpoint` and DID 1589 `AlternatingCurrentPowerSetpointMetaData`: same structure, setpoint currently in use (before limitation by 1587) and its range
* DID 921 `ExternalAccessInProgress` is writable now: on a Vitocharge VX3, Mode 6 activates the external setpoint 451, Mode 0 returns to normal operation. Together with 1587 and 451 the battery can be charged from the grid or held. Confirmed on two VX3 with Vitocal, not yet tested on a VX3 without Vitocal. Refer to [discussion #219](https://github.com/open3e/open3e/discussions/219#discussioncomment-20881656)
* DID 1824 `ThreePhaseInverterCurrentPower`: unit W, description states the sign (positive: output, negative: charging from grid). Values unchanged
* Version of `Open3Eenums.py` updated (was not updated in 0.11.0)

### 0.11.0 (2026-12-28)
* **Breaking change: output format of DIDs 272, 386 and 1138** (1138 see below). Users evaluating these DIDs via MQTT or Home Assistant have to adapt:
  * DID 272 `DomesticHotWaterFlowSensor` is decoded now instead of a hex string: `Actual`, `Minimum`, `Maximum`, `Average` in l/min, `SensorStatus` and `TapActive` (0/1, domestic hot water tapping active)
  * DID 386 `DiverterValveTargetPosition` is an enum now (`{"ID": 2, "Text": "DomesticHotWater"}` instead of `2`): 0 CentralHeating, 1 MidPosition, 2 DomesticHotWater, 3 Driving

  Thanks to M99099 for the measurements, refer to discussion #442
* Fixed: DID 1606 `IntervalStrategyProperties`, `IntegralValue` is scaled by 1/10 now, unit K x min. A raw value of 500 is 50.0 K x min as in the service menu, open3e showed 500. As the DID is writable, writing 50 used to set 5.0 K x min. If you write 1606 already, divide your values by 10, e.g. write 100.0 instead of 1000. Thanks to M99099, refer to discussion #442
* DID 1411 `ResetServiceInterval` is writable now: writing 1 resets the service interval (reported for a Vitodens 100-W, not yet tested with open3e). Variants for a Vitodens 100-W: shorter DTC lists 257, 259, 261-266 (5 entries), 1047 and 1093. Thanks to kruegchen, refer to discussion #437
* DID 1138 `AccentLedBar` (lightguide, LED bar) is writable now and decoded as enum: `{"ID": 1, "Text": "On"}` instead of `"01"`, write `Off` or `On`. Tested on a Vitodens 100-W, the HMI rejects writing. Thanks to PoleTransformer, refer to [E3onCAN PR #36](https://github.com/MyHomeMyData/E3onCAN/pull/36)
* DID 1832 `PhotovoltaicStringCurrent`: unit of `String3` is A now (was V). DID 1603 `PointOfCommonCouplingPower`: the description states the sign of `ActivePower` (positive: grid supply, negative: feed-in). Thanks to PaulSchwanitz, refer to discussion #443

### 0.10.0 (2026-12-23)
* **Breaking change: option `-dev` removed**, together with the device lists `Open3EdatapointsVcal.py`, `…Vdens.py`, `…Vair.py` and `…Vx3.py`. These lists had not been maintained for a long time and lacked most of the newer data points. Only users of `-dev` need to act: run `open3e_depictSystem` once, open3e then uses the `devices.json` it creates by default. Calling open3e with `-dev` stops with a hint. An existing `devices.json` keeps working unchanged, unless its `dpList` was edited by hand to point to one of the removed files. Thanks to philippoo66 and Dreman65 for checking, refer to issue #433
* DID 961 `SecurityAlgorithmNumber` with length 1 (Vitodens) is a variant now, taken over from the former Vitodens list
* `printdatapoints.py` removed, it is obsolete without the device lists. Thanks to philippoo66

### 0.9.1 (2026-12-22)
* Fixed: open3e did not start after a fresh installation on Python 3.12 or later ("No module named 'typing_extensions'"). python-can 4.7.0 no longer installs `typing_extensions` there, and open3e had used it without declaring it. Existing installations were not affected. A new CI job checks that all commands start after a plain installation

### 0.9.0 (2026-12-17)
* **USB-CAN adapters with slcan firmware**, e.g. a CANable, can be used directly on their serial port: `-c /dev/ttyACM0`, or `-c COM3` on Windows. This works without SocketCAN, e.g. on BSD and macOS (Windows not tested yet). Other python-can interfaces can be given as `-c interface:channel`. `-c can0` works as before. Needs `pyserial`, refer to section [USB-CAN adapter on a serial port (slcan)](#usb-can-adapter-on-a-serial-port-slcan). Many thanks to geowiwi (#427)
* Only one open3e process can use a serial port at a time, a second one stops with "in use by another process" (#427, #429)
* **DoIP**: all ECUs share one connection now. Viessmann devices serve only one at a time, so with a `devices.json` most reads failed with timeouts or "Broken pipe". The connection is closed at the end and reopened if the device closed it. Thanks to stoli89 for the report, refer to issue #338
* `open3e_depictSysDev` scans one ECU after the other when using DoIP. Scans on the CAN bus still run in parallel
* `doipclient` 1.2.2 or later is required: versions 1.2.0 and 1.2.1 can refuse the connection
* With option `-m`, the version of open3e is published on topic `<topic>/version` (retained), e.g. `0.9.0 (3748a36)`, so integrations can detect changed structures of data points. Thanks to m0baer for the suggestion, refer to issue #337

### 0.8.2 (2026-12-12)
* DID 2540 `NoiseReductionSettings` is decoded and writable, so noise reduction can be switched on and off like in the app. `Release` is the installer parameter 2540.0 (0 mode disabled, 1 operator, 2 installer only), so writing 1 unlocks the mode. `Enabled` switches the time program on and off. `Level` shows the level of the active time phase (0 none, 1 slightly reduced, 2 maximum) and is set by the device. Always write all fields: writing only `Enabled` had no effect on one device, without an error. Thanks to bu-na, guschc and Steph-74, refer to discussion #216
* DIDs 1439-1445 `NoiseReductionTimeSchedule<Day>` are decoded as time schedules (`Start`, `Stop`, `Level`)
* DID 2369 `HeatPumpCompressorStatistical`: minimum, maximum and average compressor speed since the last start are decoded (`RpsMin`, `RpsMax`, `RpsAvg`). Thanks to bu-na, refer to discussion #216
* DIDs 2369 and 2370: `starts` and `hours` are 32 bit values now, the fields `Unknown2` and `Unknown3` are gone (2369: also `Unknown1`)

### 0.8.1 (2026-12-07)
* `open3e --help` shows the git commit again instead of `(unknown)`: a build hook in `setup.py` writes it, as current setuptools_scm no longer does with a fixed version

### 0.8.0 (2026-12-07)
* **Bus guard**: open3e watches the CAN bus and stops sending while another tester, e.g. the device's own controller, changes the diagnostic session, resets a unit, starts a routine or downloads data. This protects commissioning and software updates on the internal CAN bus, refer to section [Bus guard](#bus-guard) and discussions #393 and #413. Thanks to boonkerz for the concept in open3e-esp32
* New options `--busguard`, `--guard-hold`, `--guard-dir`, `--guard-release` and `--guard-observe`, new listener command `busguard-release` and status topic `<topic>/busguard`
* Ordinary traffic of other testers delays requests only to the same unit, like e3oncan and open3e-esp32 do, refer to discussion #393
* `open3e` exits with code 2 if nothing was sent because of a hold
* `open3e_depictSystem` and `open3e_depictSysDev` write all files after the complete scan only. A scan stopped by the bus guard leaves the existing files unchanged
* New option `-J`/`--jsonout`: prints the results of each read pass (`-r`) as one JSON list to stdout, with `-t` one list per pass (JSON Lines), refer to PR #421. Thanks to geowiwi
* Notices go to stderr now: missing `devices.json`, `closing ... - bye!` with `-v` and the hint about a data point length that does not fit the codec. Scripts reading these notices from stdout need to read stderr

### 0.7.13 (2026-11-28)
* **Data points with variable length**: a variant with length `0` marks a data point whose length changes at runtime. The length of the general data point is the upper limit. Reading takes all bytes of the response, writing sends the text plus one terminating NUL without padding. Writing with service 77 is rejected for such data points, refer to discussion #415
* **DIDs 627-634 `CentralHeating<n>CircuitName`**: replaced the 12-byte variants by one variable length variant, as some devices (e.g. Vitodens) send the name plus a terminating NUL only. Changed length of DIDs 631-634 from 12 to 40 bytes like DIDs 627-630. Marked all eight DIDs as writable
* `O3EUtf8` supports writing now: text is padded with NUL bytes to the fixed length, or sent with one terminating NUL for variable length
* If a device sends a different length than defined (e.g. a heating circuit name renamed after running `open3e_depictSystem`), the value is decoded with the variable length variant anyway and a hint to run `open3e_depictSystem` again is shown
* `open3e_depictSystem`: uses the variable length variant if no variant of the measured length exists and the length does not exceed the length of the general data point
* **Note:** For devices sending names shorter than 40 bytes, please run `open3e_depictSystem` again before writing DIDs 627-634
* **DIDs 873 `LegionellaProtectionActivation`, 875 `LegionellaProtectionStartTime` and 876 `LegionellaProtectionWeekday`**: marked as writable (the hygiene program of the ViCare app), confirmed by switching it off and on and changing its start time and weekday on a Vitodens 222-W, refer to PR #418
* **Using the internal CAN bus**: added notes on the risks of using open3e on the internal CAN bus (e.g. Vitocal 200-A ie) and recommendations, refer to section [Using the internal CAN bus](#using-the-internal-can-bus) and discussions #393 and #413

### 0.7.12 (2026-11-24)
* Fixed `O3EUtf8` decoding: strings now end at the first NUL byte. Leftover bytes behind it caused a `UnicodeDecodeError`, e.g. for **DID 628 `CentralHeatingTwoCircuitName`**, refer to issue #409
* **DIDs 880-883 `Mixer<n>CircuitCentralHeatingCurve`**: marked as writable, confirmed by writing DID 880 on a Vitocal 250-A, refer to PR #410
* **DIDs 318 `WaterPressureSensor`, 322 `CompressorInletPressureSensor`, 325 `CompressorOutletPressureSensor`**: corrected the unit from `hPa` to `bar`; decoded values are unchanged, refer to PR #410
* Added new **DID 3737 `AllengraSensorOutdoorUnit`** (flow rate of the heating water, measured at the outdoor unit `0x68c` of a Vitocal 200-A); decoded **DID 3119 `RefrigerantCircuitFourWayValveStatistical`** (switching count and duration in s) and **DID 2808 `InverterInternalPowerModuleTemperature`** (standard temperature sensor layout), refer to discussion #393
* Added unit `W` to **DIDs 2626 `MaximumPowerElectricalHeater`** and **3384 `ElectricalActivePowerConsumptionLimitationDefaultValue`**
* Added unit `°C` to **DIDs 3015 `HeatSinkTemperatureSensor`, 3017 `CoolingBufferTemperatureSensor`, 3018 `HeatingCoolingBufferTemperatureSensor` and 3019 `CompressorOutletTargetTemperature`**, refer to issue #412
* Added definition for **DID 1238 `AvailableActorSensorComponents`**
* **`Devices`** enum: added device types 66 `DCIOU`, 67 `HIOU`, 68 `SCUMASTER`, 71 `OCU`, 72 `OPCU`, 73 `DCIOU` and 74 `HIOU`

### 0.7.11 (2026-10-29)
* **ZigBee devices**: decoded `Hardware-Version` (previously raw, in **40 `ZigBee*DeviceProperty` DIDs**) and device `ConnectionState` (previously raw, in **80 `ZigBee*DeviceCurrentValues` definitions**, both 57- and 68-byte variants) with new enum `ZigBeeConnectionStates`, refer to PR #402
* **`OpStates`**: corrected per issue #145 — the previous decoding (sourced from an older viGuide app version) was field-confirmed wrong; new values cross-checked against two independent reports (Philip-Wiege's systematic testing on a Vitocal 250-A, wangnick's observation of value 255 on unused heating circuits) and against the current viGuide app's data
* **`Errors`**: extended from 1098 to 1351 entries based on the current viGuide app's error catalogue; corrected two entries that were misplaced at positions 1095/1096 (`WallboxGeneralError`/`EebusConfigurationIncorrect`), which are now at their actual positions 65533/65534 together with the two special values (`ViewedErrorList`/`ErrorHasBeenConfirmed`) that had been shown there before
* Added missing enum values found by comparing against the current viGuide app: **`GasTypes`** (+1: `BioGas`), **`BusTypes`** (+2: `PWM`, `IP`), **`RemoteControls`** (+5), **`DigitalInputConfigurations`** (+6), **`PowerStates`** (+1)
* **DID 1718 `ElectricalEnergySystemConfiguration`**: decoded both previously raw bytes as `InverterType` and `SystemType`, with new enums `ElectricalEnergySystemInverterTypes` and `EnergyManagementControlUnitTypes`, based on the current viGuide app's structure mapping
* Added new **DID 3369 `ElectricalActivePowerConsumptionLimitationSettings`** (§14a EnWG load-limitation mode selector, new enum `FourteenAConfigurationModes`) and **DID 3370 `ElectricalActivePowerConsumptionLimitationSettingsConfiguration`** (raw 4-byte support-flags bitmask for the five modes of DID 3369), found in the current viGuide app

### 0.7.10 (2026-10-22)
* **Vitoair FS 300 (VCU)**: added 6-byte variants for **DIDs 1006/1007 `TargetQuickMode`/`CurrentQuickMode`** and **DID 2605 `QuickModeRuntime`**, refer to PR #398
* **Vitoair FS 300 (VCU)**: decoded previously raw **DIDs 2489 `FrostProtectionStatus`, 2493 `VentilationBypassPosition`, 2608 `FilterSettings`, 2759 `EnergyRecoveredCrossHeatExchanger`, 2946 `EnergyConsumptionElectricalPreHeater`**, and added new **DIDs 2846 `VentilationBypassDynamicVentilationLevel`, 3206 `FilterPercentageBlocked`**, refer to PR #399
* Fixed `flag_binary` not being reset after a failed sub-DID write (timeout, negative response, or length mismatch), which caused all subsequent `RawCodec` reads to return raw bytes instead of hex strings until restart; also added a length check for the encoded sub value before it is spliced into the DID payload, refer to PR #401
* CI: pinned the integration-test runner to `ubuntu-22.04`; `ubuntu-latest` (now Ubuntu 26.04) currently shares a host kernel with `ubuntu-24.04` for which no matching `linux-modules-extra` package exists yet, so the vcan module setup failed

### 0.7.9 (2026-10-14)
* Add decoding for **DID 1593 `BufferHysteresis`**, refer to PR #392

### 0.7.8 (2026-10-03)
* **DID 2428 `MixerThreeCircuitRoomEcoFunctionSettings`**: removed a stray space in the identifier to match the naming convention
* Common data point definitions version set to `20261003`
* Version of variant data point definitions and enums corrected to 20260727

### 0.7.7 (2026-08-25)
* **`open3e_depictSystem`**: device scan now stops at CAN address `0x6ef` (was `0x6ff`); addresses above `0x6ef` cannot respond because the reply address `rx = tx + 0x10` would exceed `0x6ff`

### 0.7.6 (2026-07-27)
* Added physical units (`°C`, `V`, `µA`, `rpm`, `%`, `min`, `h`, `m³`, `kWh`) to ~50 existing DID field definitions
* **DID 912 `DaylightSavingTimeActive`**: restructured from opaque `RawCodec` to typed `O3EComplexType` with 5 named byte fields; access changed ro → rw
* **DIDs 933–940 `MixerOne–EightCircuitProperty`**: new structured `O3EComplexType` definitions with 8 sub-fields each (temperatures, setpoints, flow rates)
* **DIDs 1850–1856 `ApartmentOneTimeSchedule{Mon–Sun}`**: structured with `O3EList` (start/stop time pairs with setpoints)
* **DIDs 1944–2083 `Room{One–Twenty}TimeSchedule{Mon–Sun}`** (140 DIDs): structured with `O3EList` using new `RoomSetpoints` enum
* **New enum `RoomSetpoints`**: `{2: "Reduced", 3: "Normal", 4: "Comfort"}` for room heating time schedules
* **DIDs 1139, 2426–2429**: access corrected ro → rw
* **DID 2830 `EmergencyMode`**: `RawCodec` → `O3EByteVal` (proper boolean)
* **New device-length variants**: DID 504 at 10 bytes (`DomesticHotWaterSetpointMetaData`), DID 874 at 2 bytes (`LegionellaProtectionTargetTemperatureSetpoint`)
* **DIDs 1885–1942 `Room{One–Twenty}Setpoints`**: structured with `O3EComplexType` (30 bytes) — `ComfortTemp`, `NormalTemp`, `ReducedTemp` (all `O3EInt16 signed`) plus 24 unknown bytes; previously opaque `RawCodec(30)`
* **DIDs 1886–1943 `Room{One–Twenty}CurrentValues`**: extended structure — `CurrentSetpoint` (O3EEnum `RoomSetpoints`) and `IsCurrentlyHeating` (O3EByteVal) decoded from previously unknown bytes

### 0.7.5 (2026-07-05)
* **New codec `O3ESwitch`**: decodes a device/variant-dependent payload selected by a discriminator byte (e.g. ZigBee device type), with per-case sub-structure and a fallback `default` case — see discussion #369
* **ZigBee DIDs 2086–2319 corrected**: byte ranges that are interpreted differently depending on the paired device (Climate sensor, TRV, Floor thermostat/Verteiler, Actuator NC/NO) are now decoded via `O3ESwitch` instead of a single fixed layout, fixing wrong/misleading values for non-Climate-sensor devices
* **Enum `ViCareDeviceTypes`**: added value `0` ("Empty slot - no device paired")
* `open3e_dids2md` now renders `O3ESwitch` data points, listing each device-type case (and `default`) with its own sub-fields
* **New codec `O3EFloat32`**: decodes/encodes IEEE-754 single-precision floats (e.g. DIDs 2990–2992, battery capacity/state of charge) — see discussion #27
* **New `decimals` parameter** for all numeric codecs (`O3EInt`/`O3EInt8`/`16`/`32`/`64`, `O3EFloat32`) to round decoded values and avoid noisy floating point output. Default is `0` for integer codecs (no rounding, unchanged behavior) and `2` for `O3EFloat32`
* ZigBee `SignalLevel` (`scale=2.55`) now uses `decimals=2`, e.g. `49.41` instead of `49.411764705882355`
* **Sensor unit fixes** in `Open3Edatapoints.py`: corrected swapped `unit=` on `Average` field of DID 321 (`CompressorInletTemperatureSensor`, was `hPa` → `°C`) and DID 322 (`CompressorInletPressureSensor`, was `°C` → `hPa`); fixed DID 279/281 (`BufferMid`/`BufferTopTemperatureSensor`) where `Actual` used `desc=` instead of `unit=`
* **ZigBee DIDs 2086–2143 and 2262–2319** (all 40 standard 57-byte `*DeviceCurrentValues`): replaced flat fixed-layout codec with `O3ESwitch` matching the 68-byte variant structure; named `RSSI` (off01), added `unit=` and `decimals=2` to `SignalLevel`, per-case sub-structure for all 5 device types (Climate sensor, TRV, Floor thermostat, Actuator NC/NO)

### 0.7.4 (2026-06-05)
* Write errors (device rejection, missing codec) are now reported on stdout; no output on success

### 0.7.3 (2026-05-29)
* **ZigBee DIDs 2084–2319 structured**: ZigBeeDeviceProperty (incl. ArticleNumber), ZigBeeDeviceCurrentValues in 57-byte (gas heater) and 68-byte (heat pump) variants with WorkingMode, Setpoint, Display, ChildLock fields
* **Room DIDs 1884–1943 structured**: RoomProperty (name, type, temperature control, window detection) and RoomCurrentValues (temperature, humidity min/max) in 84/85-byte variants
* **New ViGuide-derived DID structures**: fuel cell metrics (1349–1362), energy coverage matrices (1354–1373), demand coverage (1383), battery/inverter subscription DIDs (257–266, 2214 ff.)
* **Enums updated**: `ViCareDeviceTypes` (TRV, sensor, repeater, UFH actuator), `CurrentWorkingModeLevels` (Cooling=100)
* Codec convention: `Unknown*` fields now consistently use `RawCodec`

### 0.7.1 (2026-05-05)
* **New: `open3e_topology`** — reads E3 CAN bus topology from all known devices and produces a text table (stdout), JSON, and a colour-coded HTML report. Requires `devices.json` as generated by `open3e_depictSystem`. See [Bus Topology Analysis](#bus-topology-analysis) for details.
* Updated CI test matrix: Python 3.10–3.13 (dropped EOL 3.9, added 3.11–3.13); upgraded GitHub Actions to checkout@v4 and setup-python@v5
* Updated `black` dev dependency to `>=26.3.1` (fixes CVE-2024-21503, CVE-2026-32274)

### 0.6.2 (2026-04-18)
* Fixed for improved stability. See issues #346 and #347

### 0.6.1 (2026-04-08)
* Introduced list of data points in markdown format.
* Added meta data to several data points, e.g. description, unit, link to further info
* Added tool to create user defined list of data points in markdown format
* Added meta data to json formated data points as well
* Changed the structure of a lot of data points. Data points 2320 and 2735 previously returned a byte value, they now return a named enum value. Almost all sensors now return a named enum value for the sensor status value.

### 0.6.0 (2026-02-07)
* Introduced list of data points (Open3EdatapointsVariants.py) with lengths different from common data points. Via open3e_depictSystem open3e can handle those device specific data points.

### 0.5.10 (2025-12-10)
* Added support for data points 511-520
* Added support for complex addressing mode for listener mode
* Bugfix: Writing of time value (e.g. "11:30") via MQTT did not work
* Added infos about Smart Home integrations to Readme

### 0.5.9 (2025-09-19)
* Fixed issue #274 (addressing mode `0x068c.[505,506]`)

### 0.5.8 (2025-07-08)
* Added support for data points 2405-2408, 2643, 3335-3338
* Improved support for sub-dids
* Improved handling for undefined codecs

### 0.5.7 (2025-06-15)
* Added support for data points 2413-2416 & 2452-2455

### 0.5.6 (2025-06-04)
* Added support for data points of energy meters, DIDs 3228 to 3231

### 0.5.5 (2025-04-22)
* Output on command line always uses json data format

### 0.5.x (2025-03-14)
* Reading and writing of subs and using plain text implemented:<br>
`open3e -r 0x680.256.2` returns `{'ID': 31, 'Text': 'HPMUMASTER'}`<br>
`open3e -r 0x680.BusIdentification.DeviceProperty` returns the same result,<br>
`open3e -r Vical.BusIdentification.DeviceProperty` also the same if you named your 0x680 ECU to 'Vical' in devices.json.<br>
Same way working with writing values. Text and numeric form can get mixed. Case not sensitive. Can be used with 'complete' datapoints as well.
* Defaults `-c can0` and `-cnfg devices.json` implemented so no need to specify 'usually' (except you use different settings). If devices.json not found arg default will be ignored.
* All data point codecs defined are checked for correct length values. If you get an assert error please check you customer specific data point definitions!
* System information, specifically connected devices and their features, is now published when requesting it via the command `{"mode": "system"}`.
