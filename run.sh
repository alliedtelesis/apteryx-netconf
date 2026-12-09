#!/bin/bash
ROOT=`pwd`
ACTION=$1

# Check required libraries and tools
if ! pkg-config --exists glib-2.0 libxml-2.0 cunit jansson; then
        echo "Please install glib-2.0, libxml-2.0, jansson and cunit"
        echo "(sudo apt-get install build-essential libglib2.0-dev libxml2-dev libcunit1-dev libjansson-dev openssh-server socat)"
        exit 1
fi

# Build needed packages
BUILD=$ROOT/.build
mkdir -p $BUILD
cd $BUILD

# Everything runs as the user, and keeps to .build: Apteryx's socket is in
# .build/run (APTERYX_PATH), and sshd listens only on localhost, port 8830, for
# the user's own login with the test key (.build/client_key)
RUN=$BUILD/run
mkdir -p $RUN

# Generic cleanup (only what this script started, by the PID files in .build)
function stop {
        local pidfile=$1
        if [ -f $pidfile ]; then
                local pid=`cat $pidfile`
                kill $pid &> /dev/null
                for i in $(seq 50); do
                        kill -0 $pid &> /dev/null || break
                        sleep 0.1
                done
                kill -9 $pid &> /dev/null
                rm -f $pidfile
        fi
}
function quit {
	RC=$1
        stop $BUILD/sshd.pid
        stop $BUILD/apteryx-netconf.pid
        stop $BUILD/apteryxd.pid
        rm -f $RUN/apteryx
        exit $RC
}
trap "quit 130" INT TERM

# Check Apteryx install
if [ ! -d apteryx ]; then
        echo "Downloading Apteryx"
        git clone --depth 1 https://github.com/alliedtelesis/apteryx.git
        rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
fi
# (every time, so that changes in a local checkout linked from .build are used)
echo "Building Apteryx"
cd apteryx
make install DESTDIR=$BUILD
rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
cd $BUILD

# Check Apteryx XML Schema library
if [ ! -d apteryx-xml ]; then
        echo "Downloading apteryx-xml"
        git clone --depth 1 https://github.com/alliedtelesis/apteryx-xml.git
        rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
fi
echo "Building apteryx-xml"
cd apteryx-xml
rm -f $BUILD/usr/lib/libapteryx-xml.so
rm -f $BUILD/usr/lib/libapteryx-schema.so
export EXTRA_CFLAGS="-fprofile-arcs -ftest-coverage"
export EXTRA_LDFLAGS="-fprofile-arcs -ftest-coverage"
make install DESTDIR=$BUILD APTERYX_PATH=$BUILD/apteryx
rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
cd $BUILD
rm -f $BUILD/etc/apteryx/schema/*
cp $BUILD/apteryx-xml/models/*.xml $BUILD/etc/apteryx/schema/
cp $BUILD/apteryx-xml/models/*.map $BUILD/etc/apteryx/schema/
# The YANG library model, from apteryx-xml
cp $BUILD/apteryx-xml/yang/ietf-yang-library.xml $BUILD/etc/apteryx/schema/

# sshd, for the NETCONF subsystem (its own host key and config, and a key for the tests)
if [ ! -f $BUILD/ssh_host_rsa_key ]; then
        ssh-keygen -b 2048 -t rsa -f $BUILD/ssh_host_rsa_key -q -N ""
fi
if [ ! -f $BUILD/client_key ]; then
        ssh-keygen -t ed25519 -f $BUILD/client_key -q -N ""
fi
echo -e "
Port 8830
ListenAddress localhost
HostKey $BUILD/ssh_host_rsa_key
AuthorizedKeysFile $BUILD/client_key.pub
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
StrictModes no
PidFile $BUILD/sshd.pid
Subsystem netconf /usr/bin/socat STDIO UNIX:$BUILD/apteryx-netconf.sock
" > $BUILD/sshd_config

# Build
echo "Building apteryx-netconf"
if [ ! -f $BUILD/../Makefile ]; then
        export CFLAGS="-g -Wall -Werror -I$BUILD/usr/include -fprofile-arcs -ftest-coverage"
        export LDFLAGS=-L$BUILD/usr/lib
        export PKG_CONFIG_PATH=$BUILD/usr/lib/pkgconfig
        cd $BUILD/../
        ./autogen.sh
        ./configure \
                APTERYX_CFLAGS=-I$BUILD/usr/include APTERYX_LIBS=-lapteryx \
                APTERYX_XML_CFLAGS=-I$BUILD/usr/include APTERYX_XML_LIBS=-lapteryx-schema
        rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
        cd $BUILD
fi
make -C $BUILD/../
rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
cp $BUILD/../models/*.xml $BUILD/etc/apteryx/schema/
cp $BUILD/../models/*.map $BUILD/etc/apteryx/schema/
cp $BUILD/../models/netconf-logging-options $BUILD/etc/apteryx/schema/

# Check tests
echo Checking pytest coding style ...
flake8 --max-line-length=180 ../tests/*.py
rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi

# Start Apteryx and populate the database
export LD_LIBRARY_PATH=$BUILD/usr/lib
export APTERYX_PATH=$RUN
# (anything an interrupted run left)
stop $BUILD/sshd.pid
stop $BUILD/apteryx-netconf.pid
stop $BUILD/apteryxd.pid
rm -f $RUN/apteryx
$BUILD/usr/bin/apteryxd -b -p $BUILD/apteryxd.pid
rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi

# Start sshd
/usr/sbin/sshd -f $BUILD/sshd_config -E $BUILD/sshd.log
rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi

# Parameters
if [ $ACTION == "test" ]; then
        PARAM="-b"
else
        PARAM="-v"
fi

# Start netconf
rm -f $BUILD/apteryx-netconf.sock
# TEST_WRAPPER="gdb -ex run --args"
# TEST_WRAPPER="valgrind --leak-check=full"
# TEST_WRAPPER="valgrind --tool=cachegrind"
# (its messages are kept, line by line, in apteryx-netconf.log for the tests to check)
# The YANG library, with the features the tests expect (and not "magic"), as
# what decides what a device offers writes it: apteryx-netconf loads what it
# lists
$BUILD/usr/bin/apteryx-yang-library -m $BUILD/etc/apteryx/schema/ dummy test-time ether fast
rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
NETCONF="stdbuf -oL $TEST_WRAPPER ../apteryx-netconf $PARAM -m $BUILD/etc/apteryx/schema/ -l netconf-logging-options --unix $BUILD/apteryx-netconf.sock -p $BUILD/apteryx-netconf.pid"
if [ "$ACTION" == "test" ]; then
        G_SLICE=always-malloc LD_LIBRARY_PATH=$BUILD/usr/lib $NETCONF > $BUILD/apteryx-netconf.log 2>&1
        rc=$?
else
        G_SLICE=always-malloc LD_LIBRARY_PATH=$BUILD/usr/lib $NETCONF 2>&1 | tee $BUILD/apteryx-netconf.log
        rc=${PIPESTATUS[0]}
fi
if [[ $rc != 0 ]]; then quit $rc; fi
sleep 0.5
cd $BUILD/../

if [ "$ACTION" == "test" ]; then
        python3 -m pytest -v "${@:2}"
        rc=$?; if [[ $rc != 0 ]]; then quit $rc; fi
fi

# Gcov
mkdir -p .gcov
mv -f *.gcno .gcov/ 2>/dev/null || true
mv -f *.gcda .gcov/ 2>/dev/null || true
mv -f $BUILD/apteryx-xml/*.gcno .gcov/ 2>/dev/null || true
mv -f $BUILD/apteryx-xml/*.gcda .gcov/ 2>/dev/null || true
lcov -q --capture --directory . --output-file .gcov/coverage.info &> /dev/null
genhtml -q .gcov/coverage.info --output-directory .gcov/

# Done - cleanup
quit 0
