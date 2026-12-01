import os
import re
import time
import pytest
from ncclient.operations import RPCError
from conftest import connect, username

# LOGGING
# run.sh keeps apteryx-netconf's messages in .build/apteryx-netconf.log, and starts it with every operation logged

BUILD = os.path.join(os.path.dirname(__file__), '..', '.build')
LOG = os.path.join(BUILD, 'apteryx-netconf.log')
OPTIONS = os.path.join(BUILD, 'etc', 'apteryx', 'schema', 'netconf-logging-options')
ALL_OPTIONS = 'edit-config get get-config kill-session lock unlock close-session'


def _set_options(options):
    with open(OPTIONS, 'w') as f:
        f.write(options + '\n')
    # (apteryx-netconf rereads the file when it changes)
    time.sleep(0.5)


@pytest.fixture(autouse=True)
def all_options():
    yield
    with open(OPTIONS) as f:
        if f.read().strip() != ALL_OPTIONS:
            _set_options(ALL_OPTIONS)


class Logged:
    """The messages logged while in the with block"""

    def __enter__(self):
        self.size = os.path.getsize(LOG)
        return self

    def __exit__(self, *args):
        with open(LOG) as f:
            f.seek(self.size)
            self.text = f.read()
        print(self.text)

    def lines(self, start):
        # (without the client's address, which depends on how it connects)
        return [re.sub(r'@\S* id:', '@ id:', line) for line in self.text.splitlines() if line.startswith(start)]


def _config(xml):
    return f"""
<config xmlns:xc="urn:ietf:params:xml:ns:netconf:base:1.0"
        xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <test>
    {xml}
  </test>
</config>
"""


# EDIT-CONFIG


def _edit(xml, expect_error=False):
    with Logged() as log:
        m = connect()
        sid = m.session_id
        try:
            m.edit_config(target='running', config=_config(xml))
            assert not expect_error, 'edit-config should fail'
        except RPCError:
            assert expect_error, 'edit-config should not fail'
        m.close_session()
    return log.lines('EDIT-CONFIG:'), f'EDIT-CONFIG: {username}@ id:{sid}'


def test_logging_edit_config_merge():
    lines, start = _edit('<settings><priority>5</priority></settings>')
    assert lines == [f'{start} merge:/test/settings/priority=5']


def test_logging_edit_config_merge_value_with_slash():
    lines, start = _edit('<animals><animal><name>dog</name><colour>black/white</colour></animal></animals>')
    assert lines == [f'{start} merge:/test/animals/animal/dog/name=dog', f'{start} merge:/test/animals/animal/dog/colour=black/white']


def test_logging_edit_config_merge_enum():
    # (the value as stored: big is 1)
    lines, start = _edit('<animals><animal><name>mouse</name><type>big</type></animal></animals>')
    assert lines == [f'{start} merge:/test/animals/animal/mouse/name=mouse', f'{start} merge:/test/animals/animal/mouse/type=1']


def test_logging_edit_config_merge_leaf_list():
    lines, start = _edit('<animals><animal><name>parrot</name><toys><toy>bell</toy></toys></animal></animals>')
    assert lines == [f'{start} merge:/test/animals/animal/parrot/name=parrot', f'{start} merge:/test/animals/animal/parrot/toys/toy/bell=bell']


def test_logging_edit_config_replace_leaf():
    lines, start = _edit('<settings><priority xc:operation="replace">5</priority></settings>')
    assert lines == [f'{start} replace:/test/settings/priority=5']


def test_logging_edit_config_replace_leaf_list_entry():
    lines, start = _edit('<animals><animal><name>parrot</name><toys><toy xc:operation="replace">bell</toy></toys></animal></animals>')
    assert lines == [f'{start} merge:/test/animals/animal/parrot/name=parrot', f'{start} replace:/test/animals/animal/parrot/toys/toy/bell=bell']


def test_logging_edit_config_replace_list_entry():
    lines, start = _edit('<animals><animal xc:operation="replace"><name>cat</name><colour>brown</colour></animal></animals>')
    assert f'{start} replace:/test/animals/animal/cat=' in lines
    assert f'{start} replace:/test/animals/animal/cat/colour=brown' in lines


def test_logging_edit_config_create():
    lines, start = _edit('<animals><animal xc:operation="create"><name>penguin</name><type>big</type></animal></animals>')
    assert f'{start} create:/test/animals/animal/penguin=' in lines


def test_logging_edit_config_delete():
    lines, start = _edit('<settings><priority xc:operation="delete">1</priority></settings>')
    assert lines == [f'{start} delete:/test/settings/priority']


def test_logging_edit_config_remove():
    lines, start = _edit('<animals><animal><name>parrot</name><toys><toy xc:operation="remove">rings</toy></toys></animal></animals>')
    assert lines == [f'{start} remove:/test/animals/animal/parrot/toys/toy/rings', f'{start} merge:/test/animals/animal/parrot/name=parrot']


def test_logging_edit_config_invalid_value():
    lines, start = _edit('<settings><users><name>bob</name><groups>admin</groups></users></settings>', expect_error=True)
    assert lines == ['EDIT-CONFIG: Invalid value "admin" for node "groups"']


def test_logging_edit_config_failed_condition():
    lines, start = _edit('<animals><animal><name>cat</name><claws>5</claws></animal></animals>', expect_error=True)
    assert lines == ['EDIT-CONFIG: Path </test/animals/animal/cat/claws> failed condition <../../wombat>']


# GET and GET-CONFIG


def _get(config=True, filter=None):
    with Logged() as log:
        m = connect()
        sid = m.session_id
        if config:
            m.get_config(source='running', filter=filter)
        else:
            m.get(filter=filter)
        m.close_session()
    return log.lines('GET'), f"{'GET-CONFIG' if config else 'GET'}: {username}@ id:{sid}"


def test_logging_get_config():
    lines, start = _get(filter=('subtree', '<test><settings><priority/></settings></test>'))
    assert lines == [f'{start} path:/test/settings/priority']


def test_logging_get():
    lines, start = _get(config=False, filter=('subtree', '<test><settings><priority/></settings></test>'))
    assert lines == [f'{start} path:/test/settings/priority']


def test_logging_get_several():
    lines, start = _get(filter=('subtree', '<test><settings><priority/><debug/></settings></test>'))
    assert sorted(lines) == [f'{start} path:/test/settings/debug', f'{start} path:/test/settings/priority']


def test_logging_get_xpath():
    lines, start = _get(config=False, filter=('xpath', '/test/settings/priority'))
    assert lines == [f'{start} path:/test/settings/priority']


def test_logging_get_config_no_filter():
    lines, start = _get()
    assert lines == [f'{start} path:/']


# Sessions


def test_logging_lock_unlock():
    with Logged() as log:
        m = connect()
        sid = m.session_id
        m.lock(target='running')
        m.unlock(target='running')
        m.close_session()
    assert log.lines('LOCK:') == [f'LOCK: {username}@ id:{sid}']
    assert log.lines('UNLOCK:') == [f'UNLOCK: {username}@ id:{sid}']


def test_logging_kill_session():
    with Logged() as log:
        m = connect()
        other = connect()
        m.kill_session(other.session_id)
        m.close_session()
    assert log.lines('KILL-SESSION:') == [f'KILL-SESSION: {username}@ id:{m.session_id}  killed session {username}@ id:{other.session_id}']


def test_logging_close_session():
    with Logged() as log:
        m = connect()
        sid = m.session_id
        m.close_session()
    assert log.lines('CLOSE-SESSION:') == [f'CLOSE-SESSION: {username}@ id:{sid} closed']


# Options


def test_logging_options():
    """Only what the options file asks for is logged, and a change applies straight away"""
    _set_options('lock')
    with Logged() as log:
        m = connect()
        m.edit_config(target='running', config=_config('<settings><priority>5</priority></settings>'))
        m.get_config(source='running', filter=('subtree', '<test><settings><priority/></settings></test>'))
        m.get(filter=('xpath', '/test/settings/priority'))
        m.lock(target='running')
        m.unlock(target='running')
        m.close_session()
    # (of the operations' messages; run.sh's verbose mode adds others)
    operations = re.compile(r'^(EDIT-CONFIG|GET-CONFIG|GET|LOCK|UNLOCK|KILL-SESSION|CLOSE-SESSION):')
    assert [line.split(':')[0] for line in log.text.splitlines() if operations.match(line)] == ['LOCK']
