
"""
  Copyright 2023 philippoo66, abnoname
  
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

import udsoncan
#from udsoncan.client import Client
from open3e.Open3EudsClient import Open3EudsClient
from udsoncan.exceptions import *
from udsoncan.services import *

from can.interface import Bus
from udsoncan.connections import PythonIsoTpConnection
import isotp

from typing import Optional, Any
import logging
import importlib
import binascii
import os
import sys

import open3e.Open3Edatapoints
import open3e.Open3EdatapointsVariants
import open3e.Open3Ecodecs
from open3e.Open3Ecodecs import *
import open3e.Open3EbusGuard
import open3e.Open3Ecan
from open3e.Open3EbusGuard import BusGuardBlocked, GuardedIsoTpConnection
from open3e.Open3Edoip import DoipConnection

# import arbitrary python files as modules
def import_path(path):
    module_name = os.path.basename(path).replace('-', '_').replace('.py', '')
    spec = importlib.util.spec_from_loader(
        module_name,
        importlib.machinery.SourceFileLoader(module_name, path)
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[module_name] = module
    return module


class O3Eclass():
    def __init__(self, ecutx:int=0x680, ecurx:int=0,
                 doip:str=None, # doip mode if not empty  
                 can:str='can0', 
                 dev=None
                ):

        self.tx = ecutx 
        self.dev = dev  # not necessary
        self.numdps = 0

        # ECU addresses ~~~~~~~~~~~~~~~~~~
        if(ecurx == 0):
            ecurx = ecutx + 0x10

        # load general datapoints table from open3e.Open3Edatapoints.py
        self.dataIdentifiers = dict(open3e.Open3Edatapoints.dataIdentifiers["dids"])            

        # overlay dids if certain device is selected ~~~~~~~~~~~~~~~~~~
        if(dev != None):  #!?! was kommt aus config.json?!?
            if(dev != ''):  #!?! was kommt aus config.json?!?
                if('.py' in dev):
                    didmoduledev = import_path(dev)
                else:
                    # the device lists Open3EdatapointsVcal.py etc. were removed in 0.10.0 (issue #433)
                    raise ValueError(f"dev={dev!r}: expected a data point file (.py), e.g. Open3Edatapoints_680.py created by open3e_depictSystem")

                # load datapoints for selected device
                
                dataIdentifiersDev = didmoduledev.dataIdentifiers["dids"]

                # add dids not in general but in device to general
                for key,val in dataIdentifiersDev.items():
                    if not (key in self.dataIdentifiers):
                        if(val != None):
                            self.dataIdentifiers[key] = val

                # overlay device dids over general table 
                lstpops = []
                for itm in self.dataIdentifiers:
                    if not (itm in dataIdentifiersDev):
                        lstpops.append(itm)
                    elif not (dataIdentifiersDev[itm] is None):  # None means 'no change', nothing special
                        self.dataIdentifiers[itm] = dataIdentifiersDev[itm]

                # remove dids not existing with the device
                for itm in lstpops:
                    self.dataIdentifiers.pop(itm)

                # debug only - see what we have now with this device
                #for itm in dataIdentifiers:
                #    print(f"{itm}:{type(dataIdentifiers[itm]).__name__}, {dataIdentifiers[itm].string_len}")

                # probably useless but to indicate that it's not required anymore
                dataIdentifiersDev = None
                didmoduledev = None
                # for info
                self.numdps = len(self.dataIdentifiers)

        # select CAN / DoIP ~~~~~~~~~~~~~~~~~~
        self.guard = None   # bus guard, CAN only
        self.bus = None     # CAN bus, closed in close()
        if(doip != None):
            self.conn = DoipConnection(doip, ecutx)                                             # all ECUs share one session, refer to Open3Edoip.py
        else:
            # Refer to isotp documentation for full details about parameters
            isotp_params = {
                'stmin': 10,                            # Will request the sender to wait 10ms between consecutive frame. 0-127ms or 100-900ns with values from 0xF1-0xF9
                'blocksize': 0,                         # Request the sender to send 8 consecutives frames before sending a new flow control message
                'wftmax': 0,                            # Number of wait frame allowed before triggering an error
                'tx_data_length': 8,                    # Link layer (CAN layer) works with 8 byte payload (CAN 2.0)
                'tx_data_min_length': 8,                # Minimum length of CAN messages. When different from None, messages are padded to meet this length. Works with CAN 2.0 and CAN FD.
                'tx_padding': 0,                        # Will pad all transmitted CAN messages with byte 0x00.
                'rx_flowcontrol_timeout': 1000,         # Triggers a timeout if a flow control is awaited for more than 1000 milliseconds
                'rx_consecutive_frame_timeout': 1000,   # Triggers a timeout if a consecutive frame is awaited for more than 1000 milliseconds
                'override_receiver_stmin': None,        # When sending, respect the stmin requirement of the receiver if set to None.
                'max_frame_size': 4095,                 # Limit the size of receive frame.
                'can_fd': False,                        # Does not set the can_fd flag on the output CAN messages
                'bitrate_switch': False,                # Does not set the bitrate_switch flag on the output CAN messages
                'rate_limit_enable': False,             # Disable the rate limiter
                'rate_limit_max_bitrate': 1000000,      # Ignored when rate_limit_enable=False. Sets the max bitrate when rate_limit_enable=True
                'rate_limit_window_size': 0.2,          # Ignored when rate_limit_enable=False. Sets the averaging window size for bitrate calculation when rate_limit_enable=True
                'listen_mode': False                    # Does not use the listen_mode which prevent transmission.
            }
            bus = self.bus = open3e.Open3Ecan.open_bus(can)                                     # Link Layer (CAN protocol), SocketCAN or e.g. slcan, refer to Open3Ecan.py
            tp_addr = isotp.Address(isotp.AddressingMode.Normal_11bits, txid=ecutx, rxid=ecurx) # Network layer addressing scheme
            stack = isotp.CanStack(bus=bus, address=tp_addr, params=isotp_params)               # Network/Transport layer (IsoTP protocol)
            stack.set_sleep_timing(0.01, 0.01)                                                  # Balancing speed and load
            self.guard = open3e.Open3EbusGuard.get_guard(can)                                   # one per CAN interface, refer to Open3EbusGuard.py
            self.conn = GuardedIsoTpConnection(stack, self.guard, ecurx, txid=ecutx)                         # interface between Application and Transport layer

        # UDS setup ~~~~~~~~~~~~~~~~~~
        udsoncan.setup_logging()
        loglevel = logging.ERROR
        self.conn.logger.setLevel(loglevel)  #?? hier? s.u.

        # configuration for udsoncan client
        config = dict(udsoncan.configs.default_client_config)
        config['data_identifiers'] = self.dataIdentifiers
        # increase default timeout
        config['request_timeout'] = 3  # default 5, never appeared
        config['p2_timeout'] = 3       # default 1
        config['p2_star_timeout'] = 3  # default 5, never appeared
        
        # run uds client
        self.uds_client = Open3EudsClient(self.conn, config=config)
        self.uds_client.open()
        self.uds_client.logger.setLevel(loglevel)


    # utils -----------------------
    def get_did_as_int(self, v):
        try:
            did = int(eval(str(v)))
            return did
        except Exception:
            for did,cdc in self.dataIdentifiers.items():
                if(cdc.id.lower() == str(v).lower()):
                    return did
            raise ValueError(f"No DID found according to {v} on ECU {hex(self.tx)}")

    def get_sub_as_int(self, did:int, v):
        try:
            sub = int(eval(str(v)))
            return sub
        except Exception:
            for sub in range(len(self.dataIdentifiers[did].subTypes)):
                if(self.dataIdentifiers[did].subTypes[sub].id.lower() == str(v).lower()):
                    return sub
            raise ValueError(f"No Sub found according to {v} with DID {did}")


    #++++++++++++++++++++++++++++++
    # 'global' methods
    #++++++++++++++++++++++++++++++

    def readByDid(self, did, raw:bool, sub=None):
        """
        Reads a value from a Data Identifier (DID). 
        
        Depending on the provided parameters, this method retrieves the raw or decoded value of a DID. 
        If a sub-identifier (sub) is specified, the method extracts and decodes the corresponding 
        subfield from a complex DID structure.

        Parameters:
        ----------
        did : int or str
            The Data Identifier (DID) to read. Can be provided as an integer or string (idstr, .id in codec).
        raw : bool
            If True, the method operates in raw mode, returning binary data without decoding.
        sub : int or None, optional
            The index of the sub-item within a complex DID structure. If None, the entire DID is read.

        Returns:
        -------
        tuple
            - If successful:
                - decodedData : Any
                    The decoded value of the DID or subfield.
                - idstr : str
                    Identifier string for logging or error handling.
                - idid : int
                    The integer representation of the DID.
            - If an error occurs:
                - error_message : str
                    A descriptive error message.
                - error_code : str
                    A formatted error string containing the transaction ID and DID.
                - idid : int
                    The DID as an integer (0 if an error prevents resolution).

        Raises:
        ------
        ValueError
            If the specified DID does not have a corresponding codec.
        TypeError
            If the DID is not a complex type when a subfield is requested.
        IndexError
            If the specified sub-index is out of range.
        NegativeResponseException
            If the device rejects the read access due to unavailability.

        Example:
        --------
        >>> obj.readByDid(0x1234, raw=False)
        ('decoded_value', '0x1234', 4660)

        >>> obj.readByDid(0x5678, raw=True, sub=2)
        ('subfield_value', '0x5678.2', 22136)
        """
        idid = 0
        try:
            idid = self.get_did_as_int(did)

            if(sub is None):
                val, idstr = self._readByDid(idid, raw) 
                return val, idstr, idid

            if(idid not in self.dataIdentifiers):
                raise KeyError(f"No Codec specified for DID {idid}")
            
            selectedDid = self.dataIdentifiers[idid]

            if(not isinstance(selectedDid, open3e.Open3Ecodecs.O3EComplexType)):
                raise TypeError(f"DID {idid} is not complex")   
            
            isub = self.get_sub_as_int(idid, sub)

            if (isub >= len(selectedDid.subTypes) or isub < 0):
                raise IndexError(f"Sub-Item with Index {isub} does not exist with DID {idid}")
                
            selectedSub = selectedDid.subTypes[isub]

            startIndexSub = 0
            for i in range(isub):
                startIndexSub += selectedDid.subTypes[i].string_len
            stopIndexSub = startIndexSub + selectedSub.string_len

            # receive bin data directly, no codec, no conversion
            string_bin,_ = self.readPure(idid, binary=True)
            string_bin_sub = string_bin[startIndexSub:stopIndexSub]

            with open3e.Open3Ecodecs.codec_lock:
                open3e.Open3Ecodecs.flag_rawmode = raw
                decodedData = selectedSub.decode(string_bin_sub)

            return decodedData, selectedSub.id, idid
        except BusGuardBlocked:
            raise   # nothing was sent, the caller decides what to do
        except NegativeResponseException as e:
            return f'Device rejected this read access. Probably DID {idid} is not available. {e}', f'ERR/{hex(self.tx)}.{idid}', idid
        except Exception as e:
            return str(e), f'ERR/{hex(self.tx)}.{did}', idid  # idid not sure
        
                        
    # not global anymore... ;-)
    def _readByDid(self, did:int, raw:bool):
        if(did in self.dataIdentifiers):
            try:
                with open3e.Open3Ecodecs.codec_lock:
                    open3e.Open3Ecodecs.flag_rawmode = raw
                    response = self.uds_client.read_data_by_identifier([did])
            except (InvalidResponseException, UnexpectedResponseException):
                # length of response does not fit the codec. Data points with variable length
                # (e.g. heating circuit names renamed after depictSystem) are decoded nevertheless.
                varcodec = self._get_variable_length_codec(did)
                if(varcodec is None):
                    raise
                string_bin,_ = self.readPure(did, binary=True)
                if(not isinstance(string_bin, bytes)):
                    raise
                print(f"Note: Length of DID {did} at {hex(self.tx)} does not fit the codec, decoded with variable length. Running open3e_depictSystem again should fix this.", file=sys.stderr)
                with open3e.Open3Ecodecs.codec_lock:
                    open3e.Open3Ecodecs.flag_rawmode = raw
                    return varcodec.decode(string_bin), varcodec.id
            # return value and idstr
            return response.service_data.values[did], self.dataIdentifiers[did].id
        else:
            return self.readPure(did)

    def _get_variable_length_codec(self, did:int):
        # returns the variable length variant (length 0) of a data point, if the actual codec has a fixed length
        if(getattr(self.dataIdentifiers.get(did), 'string_len', None) == 0):
            return None
        return open3e.Open3EdatapointsVariants.dataIdentifiers["dids"].get(did, {}).get(0)

    @staticmethod
    def _get_common_length(did:int):
        # length of the data point in the general table, used as upper limit for data points with variable length
        codec = open3e.Open3Edatapoints.dataIdentifiers["dids"].get(did)
        return getattr(codec, 'string_len', None)

    def _check_variable_length_write(self, did:int, val, raw:bool, useService77:bool, readecu=None):
        # checks before writing a data point with variable length (codec length 0).
        # For service 77 a separate instance without device specific codecs is used (refer to Open3Eclient),
        # so the codec of the device is taken from readecu, if given.
        codecs = readecu.dataIdentifiers if readecu is not None else self.dataIdentifiers
        codec = codecs.get(did, self.dataIdentifiers[did])
        if(getattr(codec, 'string_len', None) != 0):
            return
        if(useService77):
            raise ValueError(f"DID {did} has variable length. Writing with service 77 is not supported for such data points.")
        maxlen = self._get_common_length(did)
        if(maxlen):
            open3e.Open3Ecodecs.flag_rawmode = raw
            enclen = len(codec.encode(val))
            if(enclen > maxlen):
                raise ValueError(f"Value for DID {did} is too long: {enclen} bytes, maximum is {maxlen}")


    def writeByDid(self, did, val, raw:bool, useService77=False, sub=None, readecu=None):
        #print( did, val, raw, useService77, sub)
        idid = 0
        try:
            idid = self.get_did_as_int(did)

            if(idid not in self.dataIdentifiers):
                raise KeyError(f"No Codec specified for DID {idid}")
            
            if(sub is None):
                with open3e.Open3Ecodecs.codec_lock:
                    self._check_variable_length_write(idid, val, raw, useService77, readecu)
                    return self._writeByDid(idid, val, raw, useService77)

            selectedDid = self.dataIdentifiers[idid]

            if(not isinstance(selectedDid, open3e.Open3Ecodecs.O3EComplexType)):
                raise TypeError(f"DID {idid} is not complex")   
            
            isub = self.get_sub_as_int(idid, sub)

            if (isub >= len(selectedDid.subTypes) or isub < 0):
                raise IndexError(f"Sub Index {isub} does not exist in DID {idid}")
            
            selectedSub = selectedDid.subTypes[isub]

            startIndexSub = 0
            for i in range(isub):
                startIndexSub += selectedDid.subTypes[i].string_len
            stopIndexSub = startIndexSub + selectedSub.string_len

            # receive bin data directly, no codec, no conversion
            string_bin = None  # noetig?
            if(readecu is not None):
                string_bin,_ = readecu.readPure(idid, binary=True)
            else:
                string_bin,_ = self.readPure(idid, binary=True)

            with open3e.Open3Ecodecs.codec_lock:
                # encode value to bytes
                open3e.Open3Ecodecs.flag_rawmode = raw
                string_bin_sub = bytes(selectedSub.encode(val))
                if(len(string_bin_sub) != selectedSub.string_len):
                    raise ValueError(f"Encoded value for sub {selectedSub.id} of DID {idid} has {len(string_bin_sub)} bytes, expected {selectedSub.string_len}")

                # replace bytes in did data bytes
                string_bin = string_bin[:startIndexSub] + string_bin_sub + string_bin[stopIndexSub:]

                # write back #TODO hier waere binaeres Schreiben wuenschenswert ohne Umweg ueber Codecs
                open3e.Open3Ecodecs.flag_binary = True
                try:
                    ret1,ret2 = self._writeByDid(idid, string_bin, True, useService77)
                finally:
                    # reset also on errors, otherwise every RawCodec keeps returning bytes instead of hex
                    open3e.Open3Ecodecs.flag_binary = False
            return ret1,ret2
        except BusGuardBlocked:
            raise   # nothing was sent, the caller decides what to do
        except NegativeResponseException as e:
            return f'Device rejected this write access. {e}', f'ERR/{hex(self.tx)}.{idid}'
        except Exception as e:
            return str(e), f'ERR/{hex(self.tx)}.{did}'

    # not global anymore... ;-)
    def _writeByDid(self, did:int, val, raw:bool, useService77=False):
        open3e.Open3Ecodecs.flag_rawmode = raw
        response = self.uds_client.write_data_by_identifier(did, val, useService77)
        succ = (response.valid & response.positive)
        return succ, response.code


    def readAll(self, raw:bool):
        lst = []
        for did,cdc in self.dataIdentifiers.items():
            value,idstr,_ = self.readByDid(int(did), raw=raw)
            lst.append([did, value, idstr])
        return lst 


    # reading without knowing length / codec
    def readPure(self, did:int, binary:bool=False):
        # ref https://github.com/pylessard/python-udsoncan/issues/188#issuecomment-1913654033
        response = self.uds_client.test_data_identifier([did])
        if(response.positive):
            diddata = response.data[2:]
            if(binary):
                return diddata, f"DID_{did}"
            else:
                return binascii.hexlify(diddata).decode('utf-8'), f"DID_{did}:len={len(response)-3}"
        else:
            return f"negative response, {response.code}:{response.invalid_reason}", f"DID_{did}"
    

    def close(self):
        self.uds_client.close()
        if self.bus is not None:    # a shared bus (e.g. slcan) keeps a client until shut down
            self.bus.shutdown()
            self.bus = None