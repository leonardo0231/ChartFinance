from chartfinance.log_monitor import LogTail, open_log, render


def test_tail_reads_partial_writes_and_follows_rotation(tmp_path):
    path = tmp_path / "chartfinance.log"
    tail = LogTail(path)
    assert tail.poll() == []
    path.write_bytes(b"first\npartial")
    assert tail.poll() == ["first"]
    with path.open("ab") as handle:
        handle.write(b" line\nlast on old file\n")
    with open_log(path):
        path.rename(tmp_path / "chartfinance.log.1")
    path.write_bytes(b"first on new file\n")
    assert tail.poll() == ["partial line", "last on old file", "first on new file"]
    assert tail.poll() == []


def test_render_keeps_status_and_request_readable_without_color():
    line = "2026-11-29 12:00:00,000Z WARNING chartfinance.market_brief gateway_failed status=429 request=abc"
    output = render(line)
    assert "WARNING  BRIEF" in output
    assert "Gateway attempt failed  |  status=429 request=abc" in output
    assert "\x1b[" not in output
