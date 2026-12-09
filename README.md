# Apteryx-Netconf
Netconf daemon using Apteryx as its backend store.

## Requires
```
apteryx glib-2.0, libxml-2.0
```

## Building
```
./autogen.sh
./configure
make install
```

## Usage
```bash
Usage:
  apteryx-netconf [OPTION...] - Netconf access to Apteryx

Help Options:
  -h, --help           Show help options

Application Options:
  -d, --debug          Debug
  -v, --verbose        Verbose
  -b, --background     Background
  -m, --models         Path to models(defaults to "./")
  -s, --supported      Name of a file containing a list of supported models
  -l, --logging        Name of a file containing a list of events to log
  -u, --unix           Listen on unix socket (defaults to /tmp/apteryx-netconf)
  -c, --copy           BASH command to run to copy running->startup
  -r, --remove         BASH command to run to remove startup config
  -p, --pidfile        Write the process ID to this file
```

```bash
apteryxd -b
apteryx -s /system/name alfred
apteryx -s /system/arch x86_64
apteryx-netconf -v --unix /tmp/apteryx-netconf --models models/
echo "Subsystem netconf exec socat STDIO UNIX:/tmp/apteryx-netconf" >> /etc/ssh/sshd_config
systemctl restart sshd
```

### YANG library
apteryx-netconf serves the YANG library (`/yang-library`, ietf-yang-library),
with apteryx-xml's model of it.

## Tests
run.sh builds apteryx-netconf, with Apteryx and apteryx-xml in .build (links there to local
checkouts are used as they are), and runs it with apteryxd and an sshd. All of them run as the
user and keep to .build: sshd listens on localhost port 8830 and lets in only the user, with the
key in .build/client_key, and Apteryx's socket is in .build/run.

In one terminal, build and run it, with verbose output (Ctrl-C stops it all):
```bash
./run.sh
```
In another, run the unit tests against it:
```bash
python3 -m pytest
python3 -m pytest -k test_server_capabilities
```
or try the Examples below against it.

Or build, run the unit tests and stop (arguments after "test" are passed on to pytest):
```bash
./run.sh test
./run.sh test tests/test_logging.py
google-chrome .gcov/index.html
```

## Examples
Against run.sh's apteryx-netconf (see Tests), which has the test models: it lets in the user,
with the key in .build/client_key. (copy-config to and delete-config of startup run the
commands given with -c and -r, which run.sh does not give.)
```python
import getpass
from ncclient import manager
m = manager.connect(host='localhost',
                    port=8830,
                    username=getpass.getuser(),
                    key_filename='.build/client_key',
                    hostkey_verify=False,
                    allow_agent=False,
                    look_for_keys=False)

payload = """
<config xmlns:xc="urn:ietf:params:xml:ns:netconf:base:1.0" xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <test xmlns="http://test.com/ns/yang/testing">
    <settings>
      <priority>5</priority>
    </settings>
  </test>
</config>
"""
m.edit_config(target='running', config=payload).xml

print(m.get_config(source='running', filter=('xpath', '/test/settings/priority')).xml)

print(m.get(('subtree', '<test><settings><priority /></settings></test>')).xml)

m.close_session()
```
