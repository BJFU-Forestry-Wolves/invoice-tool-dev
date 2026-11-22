from scripts.privacy_check import _scan, PUBLIC_DISABLED_MARKER


def test_public_marker_exception_is_exact_and_does_not_hide_credentials():
    marker=PUBLIC_DISABLED_MARKER.encode()
    assert not _scan('test','platform_app/api.py',marker)
    assert _scan('test','another.py',marker)
    changed=PUBLIC_DISABLED_MARKER.replace('disabled','different-value').encode()
    assert _scan('test','platform_app/api.py',changed)
    credential=('pass'+'word = '+repr('synthetic-value-123')).encode()
    assert _scan('test','platform_app/api.py',marker+b'\n'+credential)
