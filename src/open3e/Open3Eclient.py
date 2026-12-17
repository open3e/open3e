"""
   Copyright 2023 abnoname
   
   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
"""
import signal
import argparse
import sys
import time
import json
import queue
import paho.mqtt.client as paho
from udsoncan.exceptions import *
from os import path

import open3e.Open3Eclass
import open3e.Open3EbusGuard
from open3e.Open3EbusGuard import BusGuardBlocked
from open3e.system.SystemInformation import *

LISTEN_OBSERVE_S = 2      # listener mode: watch the bus before the first request, refer to Open3EbusGuard.py
GUARD_STATUS_S = 60       # listener mode: publish the status of the bus guard at least this often

def handle_exit(sig, frame):
    raise(SystemExit)

def main():

    # Add signals here to trigger normal exit of program:
    signal.signal(signal.SIGTERM, handle_exit)  # exit program on TERM signal
    signal.signal(signal.SIGINT, handle_exit)   # exit program on INT signal

    # default ECU address
    deftx = 0x680

    # ECUs and their addresses
    dicEcus = {}      # addr:ecu
    dicDevAddrs = {}  # devstr:addr

    cmnd_queue = queue.Queue()   # command queue to serialize MQTT requests

    # utils ~~~~~~~~~~~~~~~~~~~~~~~
    def getint(v):
        if isinstance(v, int):
            return v
        else:
            return int(str(v), 0)  # Automatische Erkennung von Dezimal-, Hex-, Oktal- und Binärzahlen
    
    def addr_of_dev(v) -> int: 
        if(v in dicDevAddrs):
            return int(dicDevAddrs[v])
        return getint(v)

    def dev_of_addr(addr:int):
        for key, val in dicDevAddrs.items():
            if val == addr:
                return key
        return hex(addr)


    # complex addressing: 0x680.[257,258,259] or 0x680.256 or 257,259,261 or 256 ...
    # also possibel 0x680.[257.0,258.1,259]  or 0x680.256.1 ...
    # also Vcal.BusIdentification.BusAddress or Vcal.256.BusAddress ...
    # if sub gets addressed, ecu must be given, otherwiese not clear if ecu.did or did.sub
    def eval_complex(v) -> list: 
        """ 
        this is the 'inner evaluation', called by eval_complex_list() only. 
        returns list of [ecu,did,sub] items (i.a. sub=None). 
        did and sub may be string now!! to be evaluated in class!
        """
        s = str(v).replace(' ','')
        parts = s.split(".")
        if(len(parts) == 1):
            # only did
            return [[deftx, parts[0], None]]
        
        # ecu.[...] or ecu.did or ecu.did.sub
        ecu = addr_of_dev(parts[0])
        
        if("[" in parts[1]):
            # ecu.[...]
            parts.pop(0)
            s = '.'.join(parts)
            s = s.replace('[','').replace(']','')
            parts = s.split(",")
            lst = []
            for part in parts:
                did,sub = get_didsub(part)
                lst.append([ecu,did,sub])
            return lst

        if(len(parts) == 2):
            # only ecu.did
            return [[ecu,parts[1],None]]
            
        # ecu.did.sub
        return [[ecu,parts[1],parts[2]]]


    def eval_complex_list(v) -> list:  
        """
        :param v: enum of complex addressing separated by ','
        :return: list of items [ecu,did,sub]
        """
        sl = list(str(v).replace(' ',''))
        open = 0
        for i in range(len(sl)):
            if sl[i] == '[':
                open += 1   # max 1, no nested brackets
            elif sl[i] == ']':
                open -= 1
            elif open <= 0:
                if sl[i] == ",":
                    sl[i] = ';'
        s = ''.join(sl)
        parts = s.split(';')
        lst = []
        for part in parts:
            plst = eval_complex(part)
            for itm in plst:
                lst.append(itm)
        return lst

    # gets did and sub from fraction tailing 'ecu.'
    def get_didsub(v) -> tuple: # [did,sub=none]
        """
        :param v: something representing did or did.sub
        :return: tuple of did,sub where sub=None if not given 
        """
        parts = str(v).replace(' ','').split('.')
        if (len(parts) > 1):
            return [parts[0],parts[1]]
        return [v,None]
          

    def ensure_ecu(addr:int):
        if(not (addr in dicEcus)):
            # make ecu with no name str
            ecu = open3e.Open3Eclass.O3Eclass(ecutx=addr, doip=args.doip, can=args.can, dev=None) 
            dicEcus[addr] = ecu
            dicDevAddrs[f"0x{addr:03x}"] = addr

    # bus guard ~~~~~~~~~~~~~~~~~~~~~~~
    def get_guard():
        # the bus guard of the CAN interface, None with DoIP or if switched off
        if(args.doip is not None) or (args.busguard == 'off'):
            return None
        return open3e.Open3EbusGuard.get_guard(args.can)

    def report_hold(e:BusGuardBlocked):
        print(str(e), file=sys.stderr)


    # listen events ~~~~~~~~~~~~~~~~~~~~~~~
    def on_connect(client, userdata, flags, reason_code, properties):
        if args.listen != None:
            client.subscribe(args.listen)
        mqtt_client.publish(mqttTopic + "/LWT" , "online", qos=0,  retain=True)
        # version of open3e, e.g. "0.9.0 (3748a36)", so integrations can detect changed data point structures
        mqtt_client.publish(mqttTopic + "/version" , help_version_string, qos=0,  retain=True)
        
    def on_disconnect(client, userdata, flags, reason_code, properties):
        if reason_code != 0:
            print('mqtt broker disconnected. reason_code = ' + str(reason_code))
        mqtt_client.publish(mqttTopic + "/LWT" , "offline", qos=0,  retain=True)

    def on_message(client, userdata, msg):
        topic = str(msg.topic)            # Topic in String umwandeln
        if topic == args.listen:
            try:
                payload = json.loads(msg.payload.decode())  # Payload in Dict umwandeln
                cmnd_queue.put(payload)
            except Exception:
                print('bad payload: ' + str(msg.payload)+'; topic: ' + str(msg.topic))
                mqtt_client.publish(mqttTopic + "/ERR", 'bad payload: ' + str(msg.payload))
                payload = ''


    # subs  ~~~~~~~~~~~~~~~~~~~~~~~
    def listen(readdids=None, timestep=0):
        if(args.mqtt == None):
            raise Exception('mqtt option is mandatory for listener mode')

        def getaddr(cd) -> int:
            if 'addr' in cd: 
                return getint(addr_of_dev(cd['addr']))
            else: 
                return deftx        

        def cmnd_loop():
            def get_dids(cd):
                # returns list of sub-dids: [[address, did, sub], ...]
                didstr = ''
                addr = getaddr(cd)
                for did in cd['data']:
                    if len(didstr) > 0:
                        didstr += ','
                    if type(did) == str and str(did).count('.[') > 0:
                        # Complex addressing mode using list of dids
                        didstr += str(did)
                    elif type(did) == str and str(did).count('.') > 0:
                        # Some other kind of sub addressing mode
                        if did.strip()[0:2].lower() == '0x':
                            # 1st Parameter starts with '0x' => ECU hex address => addressing mode addr.did.sub
                            didstr += str(did)
                        else:
                            # 1st Parameter is not an ECU address => addressing mode did.sub
                            didstr += str(addr)+'.'+str(did)
                    else:
                        # no sub addressing mode
                        didstr += str(addr)+'.'+str(did)
                return eval_complex_list(didstr)

            cmnds = ['read','read-json','read-raw','read-pure','read-all','read-all-json','write','write-raw','write-sid77','write-raw-sid77', 'system', 'busguard-release']
            guard = get_guard()
            guard_published = {"state": None, "at": 0.0}

            def publish_guard_status(force=False):
                # retained status of the bus guard on <topic>/busguard: on change and every 60 s,
                # so the counters can be followed while the bus is free as well
                if guard is None:
                    return
                st = guard.status()
                now = time.time()
                if (not force) and st["state"] == guard_published["state"] and \
                   now - guard_published["at"] < GUARD_STATUS_S:
                    return
                if st["state"] != guard_published["state"] and guard_published["state"] is not None:
                    print(open3e.Open3EbusGuard.describe(st) if st["state"] == "hold" else "Bus guard: bus is free again, continuing")
                guard_published["state"] = st["state"]
                guard_published["at"] = now
                mqtt_client.publish(mqttTopic + "/busguard", json.dumps(st), qos=0, retain=True)

            if guard is not None:
                print(f"Bus guard: watching {args.can} for {LISTEN_OBSERVE_S} s before sending...")
                st = guard.observe(LISTEN_OBSERVE_S)
                if st["state"] == "hold":
                    print(open3e.Open3EbusGuard.describe(st))
                guard_published["state"] = st["state"]
                guard_published["at"] = time.time()
                mqtt_client.publish(mqttTopic + "/busguard", json.dumps(st), qos=0, retain=True)

            if(readdids != None):
                jobs =  eval_complex_list(readdids)  # hier kommt schon [ecu,did,sub] 
                next_read_time = time.time()

            while True:
                try:
                    cd = cmnd_queue.get_nowait()
                except queue.Empty:
                    cd = None
                publish_guard_status()
                if cd is not None:
                    try:
                        if not cd['mode'] in cmnds:
                            print('bad mode value = ' + str(cd['mode']) + '\nSupported commands are: ' + json.dumps(cmnds)[1:-1])

                        elif cd['mode'] in ['read','read-json','read-raw']:
                            dids = get_dids(cd)
                            for did in dids:
                                addr = did[0]
                                ensure_ecu(addr) 
                                didsub = did[1:]
                                readbydid(addr, didsub[0], json=(cd['mode']=='read-json'), raw=(cd['mode']=='read-raw'), sub=didsub[1])
                                time.sleep(0.01)            # 10 ms delay before next request

                        elif cd['mode'] == 'read-pure':
                            dids = get_dids(cd)
                            for did in dids:
                                addr = did[0]
                                ensure_ecu(addr) 
                                readpure(addr, getint(did[1]))
                                time.sleep(0.01)            # 10 ms delay before next request

                        elif cd['mode'] in ['read-all','read-all-json']:
                            addr = getaddr(cd)
                            if(args.verbose == True):
                                print(f"reading {hex(addr)}, {dicEcus[addr].numdps} datapoints, please be patient...")
                            lst = dicEcus[addr].readAll(args.raw)
                            for itm in lst:
                                showread(addr=addr, did=itm[0], value=itm[1], idstr=itm[2], fjson=(cd['mode']=='read-all-json'))

                        elif cd['mode'] == 'write':
                            for wd in cd['data']:
                                if type(wd[1]) == str:
                                    try:
                                        didVal = json.loads(wd[1])    # value: if string try to parse as json
                                    except Exception:
                                        didVal = wd[1]  # value could not be parsed as json, keep string value. This is the case for e.g. time values as "11:30"
                                else:
                                    didVal = wd[1]  # value: if mqtt payload already parsed
                                didKey = get_dids({"data":[wd[0]],"addr":getaddr(cd)})[0]  # Get [addr, did, sub]
                                ensure_ecu(didKey[0])
                                dicEcus[didKey[0]].writeByDid(didKey[1], didVal, raw=False, sub=didKey[2]) 
                                time.sleep(0.1)
                        
                        elif cd['mode'] == 'write-raw':
                            for wd in cd['data']:
                                didVal = str(wd[1]).replace('0x','')    # val is submitted as hex string
                                didKey = get_dids({"data":[wd[0]],"addr":getaddr(cd)})[0]  # Get [addr, did, sub]
                                ensure_ecu(didKey[0])
                                dicEcus[didKey[0]].writeByDid(didKey[1], didVal, raw=True, sub=didKey[2]) 
                                time.sleep(0.1)
                            
                        elif cd['mode'] == 'write-sid77':
                            for wd in cd['data']:
                                if type(wd[1]) == str:
                                    try:
                                        didVal = json.loads(wd[1])    # value: if string try to parse as json
                                    except Exception:
                                        didVal = wd[1]  # value could not be parsed as json, keep string value. This is the case for e.g. time values as "11:30"
                                else:
                                    didVal = wd[1]  # value: if mqtt payload already parsed
                                didKey = get_dids({"data":[wd[0]],"addr":getaddr(cd)})[0]  # Get [addr, did, sub]
                                addr = didKey[0]
                                ensure_ecu(addr)
                                ecu77 = open3e.Open3Eclass.O3Eclass(ecutx=addr+2, doip=args.doip, can=args.can, dev=args.dev)
                                try:
                                    ecu77.writeByDid(didKey[1], didVal, raw=False, useService77=True, sub=didKey[2], readecu=dicEcus[addr])
                                finally:
                                    ecu77.close()
                                time.sleep(0.1)
                        
                        elif cd['mode'] == 'write-raw-sid77':
                            for wd in cd['data']:
                                didVal = str(wd[1]).replace('0x','')    # val is submitted as hex string
                                didKey = get_dids({"data":[wd[0]],"addr":getaddr(cd)})[0]  # Get [addr, did, sub]
                                addr = didKey[0]
                                ensure_ecu(addr)
                                ecu77 = open3e.Open3Eclass.O3Eclass(ecutx=addr+2, doip=args.doip, can=args.can, dev=args.dev)
                                try:
                                    ecu77.writeByDid(didKey[1], didVal, raw=True, useService77=True, sub=didKey[2], readecu=dicEcus[addr])
                                finally:
                                    ecu77.close()
                                time.sleep(0.1)

                        elif cd['mode'] == 'busguard-release':
                            if guard is not None:
                                guard.release()
                                print("Bus guard: hold released by command")
                                publish_guard_status(force=True)

                        elif cd['mode'] == 'system':
                            SystemInformation.publish(
                                mqtt_client=mqtt_client,
                                mqtt_topic=mqttTopic,
                                ecus=dicEcus,
                                get_mqtt_topic_callback=get_mqtt_topic,
                                verbose=args.verbose
                            )
                            time.sleep(0.1)
                    except BusGuardBlocked as e:
                        # nothing was sent. Commands are not deferred, a write ten minutes later would be a surprise.
                        # Cyclic reads are just dropped, the status on <topic>/busguard tells why.
                        if not cd.get('cyclic', False):
                            print(f"command not executed: {e}")
                            mqtt_client.publish(mqttTopic + "/ERR", f"command not executed: {e}")
                        publish_guard_status()

                else:
                    if (readdids != None):
                        if (next_read_time > 0) and (time.time() > next_read_time):
                            # add dids to read to command queue
                            if(args.json == True):
                                read_mode = 'read-json'
                            else:
                                read_mode = 'read'
                            if (guard is None) or (not guard.blocked()):    # skip the cycle while the bus guard holds
                                for ecudidsub in jobs:
                                    did = ecudidsub[1]
                                    if(ecudidsub[2] is not None):
                                        did = f"{ecudidsub[1]}.{ecudidsub[2]}"
                                    cmnd_queue.put({'mode':read_mode,'addr': ecudidsub[0],'data': [did], 'cyclic': True})
                            if(timestep != None):
                                next_read_time = next_read_time + int(timestep)
                            else:
                                next_read_time = 0    # Don't do it again
                        
                time.sleep(0.01)

        print("Enter listener mode, waiting for commands on mqtt...")
        # and go...
        cmnd_loop() 


    def readbydid(addr:int, did:any, json=None, raw=None, msglvl=0, sub=None):
        if(raw == None): 
            raw = args.raw
        value,idstr,idid =  dicEcus[addr].readByDid(did, raw, sub)
        showread(addr, idid, value, idstr, json, msglvl)    


        
    def readpure(addr:int, did:int, json=None, msglvl=0):
        value,idstr =  dicEcus[addr].readPure(did)
        showread(addr, did, value, idstr, json, msglvl)    

    jsonout = []  # read results of the current pass, for --jsonout
    def showread(addr, did, value, idstr, fjson=None, msglvl=0):   
        """
        :param msglvl: bcd: 1=didnr, 2=didname, 4=ecuaddr
        """
        def mqttdump(topic, obj):
            if (type(obj)==dict):
                for k,itm in obj.items():
                    mqttdump(topic+'/'+str(k),itm)
            elif (type(obj)==list):
                for k in range(len(obj)):
                    mqttdump(topic+'/'+str(k),obj[k])
            else:
                ret = mqtt_client.publish(topic, str(obj))

        if(fjson == None): 
            fjson = args.json

        if(mqtt_client != None):
            if(fjson):
                # Send one JSON message
                ret = mqtt_client.publish(get_mqtt_topic(addr, did, idstr), json.dumps(value))
            else:
                # Split down to scalar types
                mqttdump(get_mqtt_topic(addr, did, idstr), value)

            if(args.verbose == True):
                print (dev_of_addr(addr), did, idstr, json.dumps(value))
        else:
            if(args.jsonout):
                jsonout.append({"ecu": dev_of_addr(addr), "did": did, "id": idstr, "value": value})
            elif(args.verbose == True):
                print (dev_of_addr(addr), did, idstr, json.dumps(value))
            else:
                mlst = []
                if((msglvl & 4) != 0):  # ecuaddr
                    mlst.append(str(hex(addr)))
                if((msglvl & 1) != 0):  # didnr
                    mlst.append(str(did))
                if((msglvl & 2) != 0):  # didname
                    mlst.append(idstr)
                mlst.append(json.dumps(value))      # v0.5.5: Use json formatted output instead of plain string
                msg = " ".join(mlst)
                print(msg)

    def get_mqtt_topic(addr, did, idstr):
        return f"""{mqttTopic}/{mqttformatstring.format(
            ecuAddr=addr,
            device=dev_of_addr(addr),
            didName=idstr,
            didNumber=did
        )}"""

    def print_write(ecu, did, sub, val, raw=False, f77=False):
        s = "write"
        if(raw):
            s += " raw"
        if(f77):
            s += " f77"
        if(sub is None):
            print(f"{s}: {ecu}.{did} = {json.dumps(val)}")          # v0.5.5: Use json formatted output instead of plain string
        else:
            print(f"{s}: {ecu}.{did}.{sub} = {json.dumps(val)}")    # v0.5.5: Use json formatted output instead of plain string

    def get_package_version_string():
        package_name = "open3e"

        try:
            from importlib.metadata import version
            package_version = version(package_name)
        except ImportError:
            package_version = "unknown"

        try:
            from open3e import _scm_version as scm_version
            git_ref = scm_version.git_ref
        except ImportError:
            git_ref = "unknown"

        return f'{package_version} ({git_ref})'

    #~~~~~~~~~~~~~~~~~~~~~~
    # Main
    #~~~~~~~~~~~~~~~~~~~~~~
    help_version_string = get_package_version_string()

    parser = argparse.ArgumentParser(fromfile_prefix_chars='@', epilog=f'open3e {help_version_string}')
    parser.add_argument("-c", "--can", type=str, help="use can device, e.g. can0, or a USB-CAN adapter with slcan firmware, e.g. /dev/ttyACM0 or slcan:COM3")
    parser.add_argument("-d", "--doip", type=str, help="use doip access, e.g. 192.168.1.1")
    parser.add_argument("-dev", "--dev", type=str, help="boiler type --dev vdens or --dev vcal || pv/battery --dev vx3")
    parser.add_argument("-tx", "--ecuaddr", type=str, help="ECU Address")
    parser.add_argument("-cnfg", "--config", type=str, help="json configuration file")
    parser.add_argument("-a", "--scanall", action='store_true', help="dump all dids")
    parser.add_argument("-r", "--read", type=str, help="read did, e.g. 0x173,0x174")
    parser.add_argument("-w", "--write", type=str, help="write did, e.g. -w 396=D601 (raw data only!)")
    parser.add_argument("-f77", "--forcesid77", action='store_true', help="force the use of serive 0x77 for writing of a did")
    parser.add_argument("-raw", "--raw", action='store_true', help="return raw data for all dids")
    parser.add_argument("-t", "--timestep", type=str, help="read continuous with delay in s")
    parser.add_argument("-l", "--listen", type=str, help="mqtt topic to listen for commands, e.g. open3e/cmnd")
    parser.add_argument("-m", "--mqtt", type=str, help="publish to server, e.g. 192.168.0.1:1883:topicname")
    parser.add_argument("-mfstr", "--mqttformatstring", type=str, help="mqtt formatstring e.g. {didNumber}_{didName}")
    parser.add_argument("-muser", "--mqttuser", type=str, help="mqtt username:password")
    parser.add_argument("-mcid", "--mqttclientid", type=str, help="mqtt client id of open3e")
    parser.add_argument("-j", "--json", action='store_true', help="send JSON structure")
    parser.add_argument("-J", "--jsonout", action='store_true', help="print the results of each read pass as one JSON list to stdout")
    parser.add_argument("-v", "--verbose", action='store_true', help="verbose info")
    parser.add_argument("--busguard", choices=['on','off'], default='on', help="bus guard: stop sending while another tester programs a control unit (CAN only, default: on)")
    parser.add_argument("--guard-hold", type=float, metavar="MIN", help=f"bus guard: minutes without sending after the last critical frame (default: {open3e.Open3EbusGuard.HOLD_S // 60})")
    parser.add_argument("--guard-dir", type=str, metavar="DIR", help="bus guard: directory of the status file shared between open3e processes (default: $OPEN3E_BUSGUARD_DIR or /tmp)")
    parser.add_argument("--guard-release", action='store_true', help="bus guard: end a running hold, e.g. when commissioning is finished")
    args = parser.parse_args()


    if(args.can == None):
        args.can = 'can0' 

    if(args.ecuaddr != None):
        deftx = getint(args.ecuaddr)

    # bus guard ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    open3e.Open3EbusGuard.configure(enabled=(args.busguard == 'on'),
                                    hold=(args.guard_hold * 60 if args.guard_hold is not None else None),
                                    state_dir=args.guard_dir)
    if args.guard_release and args.doip is None:
        open3e.Open3EbusGuard.BusGuard(args.can, state_dir=args.guard_dir).release()
        print(f"Bus guard: hold on {args.can} released")
        if (args.listen is None) and (args.read is None) and (args.write is None) and (not args.scanall):
            return

    # list of ECUs ~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    if(args.config != None):
        if(args.config == 'dev'):  # short
            args.config = 'devices.json'
    elif(args.dev is None):
        # default since V0.4.0
        args.config = 'devices.json'

    if((args.config != None) and path.isfile(args.config)):
        # get configuration from file
        with open(args.config, 'r') as file:
            devjson = json.load(file)
        # make ECU list
        for device, config in devjson.items():
            addrtx = getint(config.get("tx"))
            dplist = config.get("dpList")
            # make ecu
            ecu = open3e.Open3Eclass.O3Eclass(ecutx=addrtx, doip=args.doip, can=args.can, dev=dplist)
            dicEcus[addrtx] = ecu
            dicDevAddrs[device] = addrtx
    else:
        if(args.config is not None):
            print(f"Configuration file {args.config} not found, continuing with generic DID list, ECU {hex(deftx)}", file=sys.stderr)
        # only default device
        ecu = open3e.Open3Eclass.O3Eclass(ecutx=deftx, doip=args.doip, can=args.can, dev=args.dev)
        dicEcus[deftx] = ecu
        name = hex(deftx) if (args.dev is None) else args.dev  #TODO args.dev may be s/t like 'OpenE3datapoints_680.py'...
        dicDevAddrs[name] = deftx
        

    # MQTT setup ~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    mqtt_client = None
    if(args.mqtt != None):
        if (args.mqttclientid != None):
            open3e_client_id = args.mqttclientid
        else:
            open3e_client_id = "Open3E" + '_' + str(int(time.time()*1000))
        mqtt_client = paho.Client(paho.CallbackAPIVersion.VERSION2, open3e_client_id)  # Unique mqtt id using timestamp
        if(args.mqttuser != None):
            mlst = args.mqttuser.split(':')
            mqtt_client.username_pw_set(mlst[0], password=mlst[1])
        mlst = args.mqtt.split(':')
        mqttTopic = mlst[2] 
        if(args.mqttformatstring == None):
            mqttformatstring = "{didName}" # default
        else:
            mqttformatstring = args.mqttformatstring
        mqtt_client.on_connect = on_connect
        mqtt_client.on_disconnect = on_disconnect
        mqtt_client.will_set(mqttTopic + "/LWT", "offline", qos=0,  retain=True)
        mqtt_client.on_message = on_message
        mqtt_client.connect(mlst[0], int(mlst[1]))
        mqtt_client.reconnect_delay_set(min_delay=1, max_delay=30)
        mqtt_client.loop_start()
        

    # do what has to be done  ~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    exit_code = 0
    try:
        # listener mode
        if(args.listen != None):
            listen(args.read, args.timestep)

        # read cmd line reads
        elif(args.read != None):
            jobs = eval_complex_list(args.read)
            #mlvl = 0  # only val 
            mlvl = 5 if(args.verbose) else 0
            if(len(jobs) > 1): mlvl |= 1  # show did nr
            held = False
            while(True):
                try:
                    for ecudidsub in jobs:
                        ensure_ecu(ecudidsub[0])
                        readbydid(addr=ecudidsub[0], did=ecudidsub[1], raw=args.raw, msglvl=mlvl, sub=ecudidsub[2])
                        time.sleep(0.02)
                    if(args.jsonout):
                        print(json.dumps(jsonout), flush=True)
                        jsonout.clear()
                    if held:
                        held = False
                        print("Bus guard: bus is free again, continuing", file=sys.stderr)
                except BusGuardBlocked as e:
                    jsonout.clear()     # drop the incomplete pass
                    if(args.timestep == None):
                        raise
                    if not held:        # report once, skip cycles until the hold ends
                        held = True
                        report_hold(e)
                if(args.timestep != None):
                    time.sleep(float(args.timestep))
                else:
                    break

        # write to did
        elif(args.write != None):
            if(args.raw == True):
                jobs = args.write.split(",")
                for job in jobs:
                    writeArg = job.split("=")
                    lsteds = eval_complex(writeArg[0])
                    ecu = lsteds[0][0]  # int
                    did = lsteds[0][1]  # may be string
                    sub = lsteds[0][2]  # may be None or string
                    val=str(writeArg[1]).replace("0x","")     #!?!?!?
                    if args.forcesid77:
                        ensure_ecu(ecu)
                        print_write(ecu, did, sub, val, raw=True, f77=True)
                        ecu77 = open3e.Open3Eclass.O3Eclass(ecutx=ecu+2, doip=args.doip, can=args.can, dev=args.dev)
                        succ,code = ecu77.writeByDid(did, val, raw=True, useService77=True, sub=sub, readecu=dicEcus[ecu])
                        ecu77.close()
                    else:
                        ensure_ecu(ecu)
                        print_write(ecu, did, sub, val, raw=True)
                        succ,code = dicEcus[ecu].writeByDid(did, val, raw=True, useService77=False, sub=sub)
                    if succ is not True:
                        print(f"[ERROR] write: {succ}, code: {code}")
            elif(args.json == True):
                writeArg = args.write.split("=")
                lsteds = eval_complex(writeArg[0])
                ecu = lsteds[0][0]
                did = lsteds[0][1]
                sub = lsteds[0][2]
                val = json.loads(writeArg[1])
                if args.forcesid77:
                    ensure_ecu(ecu)
                    print_write(ecu, did, sub, val, f77=True)
                    ecu77 = open3e.Open3Eclass.O3Eclass(ecutx=ecu+2, doip=args.doip, can=args.can, dev=args.dev)
                    succ,code = ecu77.writeByDid(did, val, raw=False, useService77=True, sub=sub, readecu=dicEcus[ecu])
                    ecu77.close()
                else:
                    ensure_ecu(ecu)
                    print_write(ecu, did, sub, val)
                    succ,code = dicEcus[ecu].writeByDid(did, val, raw=False, useService77=False, sub=sub)
                if succ is not True:
                    print(f"[ERROR] write: {succ}, code: {code}")
            else:
                jobs = args.write.split(",")
                for job in jobs:
                    writeArg = job.split("=")
                    lsteds = eval_complex(writeArg[0])
                    ecu = lsteds[0][0]  # int
                    did = lsteds[0][1]  # may be string
                    sub = lsteds[0][2]  # may be None or string
                    val = writeArg[1]   # must be decoded form
                    if args.forcesid77:
                        ensure_ecu(ecu)
                        print_write(ecu, did, sub, val, f77=True)
                        ecu77 = open3e.Open3Eclass.O3Eclass(ecutx=ecu+2, doip=args.doip, can=args.can, dev=args.dev)
                        succ,code = ecu77.writeByDid(did, val, raw=False, useService77=True, sub=sub, readecu=dicEcus[ecu])
                        ecu77.close()
                    else:
                        ensure_ecu(ecu)
                        print_write(ecu, did, sub, val)
                        succ,code = dicEcus[ecu].writeByDid(did, val, raw=False, useService77=False, sub=sub)
                    if succ is not True:
                        print(f"[ERROR] write: {succ}, code: {code}")
            time.sleep(0.1)

        # read all
        elif(args.scanall == True):
            msglvl = 1  # show did nr
            if(len(dicEcus) > 1):
                msglvl = 5  # show ECU addr also
            for addr,ecu in dicEcus.items():
                #? if(args.verbose == True):
                print(f"reading {hex(addr)}, {dicEcus[addr].numdps} datapoints, please be patient...")
                lst = ecu.readAll(args.raw)
                for itm in lst:
                    showread(addr=addr, did=itm[0], value=itm[1], idstr=itm[2], msglvl=msglvl)

    except BusGuardBlocked as e:
        # nothing was sent: another tester is programming a control unit
        report_hold(e)
        exit_code = 2
    except (KeyboardInterrupt, SystemExit):
        # <CTRL>-C, SIGINT or SIGTERM to stop
        # Use <kill -s SIGINT pid> to send SIGINT
        # Use <kill -s SIGTERM pid> to send SIGTERM
        pass

    # close all connections before exit
    for ecu in dicEcus.values():
        if(args.verbose):
            print(f"closing {hex(ecu.tx)} - bye!", file=sys.stderr)
        ecu.close()

    if(mqtt_client != None):
        if(args.verbose):
            print("closing MQTT client")
        mqtt_client.publish(mqttTopic + "/LWT" , "offline", qos=0,  retain=True)  #TODO clean way?
        mqtt_client.disconnect()

    if exit_code != 0:
        sys.exit(exit_code)


if __name__ == "__main__":
    main()