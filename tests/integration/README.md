## Overview
Tests an open3e process against an instance of [virtualE3](https://github.com/philippoo66/vitualE3). For canbus communication a [virtual](https://netmodule-linux.readthedocs.io/en/latest/howto/can.html#virtual-can-interface-vcan) can interface is used.



## How to run tests localy (linux)
### Prerequisities
* Linux host with loaded [vcan kernel module](https://netmodule-linux.readthedocs.io/en/latest/howto/can.html#virtual-can-interface-vcan) (may be already installed/loaded depending on the used linux distribution).
* A running instance of [virtualE3](https://github.com/philippoo66/vitualE3) that uses the provided [test data](tests/integration/test_data).
* A running mqtt broker that listens on `127.0.0.1:1883` and allows anonymous authentication. See open3e mqtt [test configuration](../util/open3e_cmd.py) for details.
* Alternatively the [Docker Compose](https://docs.docker.com/compose/) test environment can be used, that will start a preconfigured [virtualE3](https://github.com/philippoo66/vitualE3) and mqtt broker instance. See below for details how to interact with the compose environment.

### Create vcan interface

Create a virtual can interface for communitcation between a open3e and virtualE3.

The tests use `vcan3`, so that a simulator on `vcan0` used for other purposes is not affected.

```
modprobe vcan
```

```
ip link add dev vcan3 type vcan
ip link set vcan3 up
```

See also: [virtual-can-interface](https://netmodule-linux.readthedocs.io/en/latest/howto/can.html#virtual-can-interface-vcan)


### Start docker compose environment

The compose file manages a preconfigured mqtt broker ([mosquitto](https://mosquitto.org/)) and [virtualE3](https://github.com/philippoo66/vitualE3) instance.

```
cd /open3e/tests/integration
docker compose up -d
```

This starts all services detached. To inspect logs from the services use `docker compose logs -f`.

To start/stop the services without recreating the containers use `docker compose st(art|op)`.

To cleanup your docker containers/network use `docker compose down`.

If an mqtt broker is already running on `127.0.0.1:1883` (check with `ss -ltn | grep 1883`), start only the virtualE3 service. Tests using mqtt fail with `[Errno 111] Connection refused` if no broker listens there.

```
cd /open3e/tests/integration
docker compose up virtuale3 -d
```

### Execute the tests

```
cd /open3e
pip install .[dev]
pytest --cov=open3e tests/integration
```