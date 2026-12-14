from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'pc'))
from mybox_bench.transport import Transport
import mybox_bench.transport as module


def test_failed_open_cleanup_releases_com_port(monkeypatch):
    class Port:
        closed=False
        def reset_input_buffer(self): raise OSError('USB removed')
        def close(self): self.closed=True
    port=Port(); monkeypatch.setattr(module.serial,'Serial',lambda *a,**k:port)
    transport=Transport()
    with pytest.raises(OSError): transport.open('COM7')
    assert transport.port is None and port.closed


def test_usb_removal_during_close_does_not_leave_a_connected_port():
    class Port:
        def close(self): raise OSError('USB removed')
    transport=Transport(); transport.port=Port(); transport.close()
    assert transport.port is None
