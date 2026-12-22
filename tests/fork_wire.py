"""Exercise the Hub's native Places calls against scripted management replies."""

from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def build_caller(work):
    # Compile a test entry alongside the actual Hub module. The temporary
    # Program grants only Clock and the class handle: no secrets or network.
    for name in ("hirsel.hdata", "hirsel.lock"):
        shutil.copyfile(ROOT / name, work / name)
    for name in ("harness", "lash_hub", "lash_session", "notes"):
        for path in (ROOT / name).rglob("*"):
            if path.suffix in (".hirsel", ".hdata") and path.is_file():
                dest = work / path.relative_to(ROOT)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
    hub = work / "lash_hub"
    shutil.copyfile(ROOT / "tests/fork_wire.hirsel", hub / "fork_wire.hirsel")
    manifest = hub / "hirsel.hdata"
    source = manifest.read_text()
    library = source[:source.index("    program:")]
    manifest.write_text(library.replace("sources: [", 'sources: [("fork_wire.hirsel", "main"), ', 1) + """\
    program: Some(Program(grants: Some([Clock, Places(parameter: "sessions", class: "sessions")]))),
)
""")
    binary = work / "caller"
    subprocess.run([
        "hirsel", "build", "lash_hub", "--entry", "local/lash_hub@1/main/fork_wire",
        "--frozen", "--backend", "direct", "-o", binary,
    ], cwd=work, check=True)
    return binary


def word(value):
    return value.to_bytes(8, "little")


def field(value):
    return word(len(value)) + value


class ForkWire(unittest.TestCase):
    def test_scoped_replay(self):
        with tempfile.TemporaryDirectory() as work:
            binary = build_caller(Path(work))
            peer, caller = socket.socketpair()
            with peer, caller, subprocess.Popen(
                [binary], stdin=caller, env={"HIRSEL_PLACES": "0"}
            ) as child:
                caller.close()
                peer.settimeout(8)
                try:
                    with peer.makefile("rb") as stream:
                        self.exchange(peer, stream)
                    self.assertEqual(child.wait(timeout=5), 0)
                finally:
                    peer.shutdown(socket.SHUT_RDWR)

    def exchange(self, peer, stream):
        def receive(tag):
            size = int.from_bytes(stream.read(8), "little")
            self.assertTrue(0 < size < 65536)
            frame = stream.read(size)
            self.assertEqual(len(frame), size)
            self.assertEqual(frame[0], tag)
            return frame[1:]

        def reply(data):
            peer.sendall(field(data))

        # One tenant prefix, no template or pool. Physical cut with a
        # nonzero boundary and a distinct 32-byte root commitment.
        tail = word(0) + word(1) + field(b"\x01a") + word(0) + b"\x00"
        cut = word(123) + word(9) + bytes(4) + b"\x02" + word(6) * 6 + b"X" * 32
        source = field(b"\x01a\x04root")
        destination = field(b"\x01a\x03arm")
        birth = field(b"parent")
        reach = field(b"child") + field(b"/place/child/hirsel")

        self.assertEqual(receive(15), source + tail)
        reply(b"\x00" + birth + word(3))
        resolve = receive(7)
        prefix = source + birth + b"\x01" + word(17) + b"\x00"
        ticket = resolve[len(prefix) + 8:len(prefix) + 24]
        self.assertEqual(len(ticket), 16)
        self.assertEqual(resolve, prefix + field(ticket) + tail)
        reply(b"\x19")  # lost confirmation
        self.assertEqual(receive(7), resolve)
        reply(b"\x00" + cut)

        fork = receive(8)
        offset = len(destination)
        size = int.from_bytes(fork[offset:offset + 8], "little")
        seed = fork[offset + 8:offset + 8 + size]
        for part in (b"scripted", b"root", b"reader"):
            self.assertIn(part, seed)
        self.assertEqual(fork, destination + field(seed) + source + birth
                         + b"\x03" + cut + field(ticket) + tail)
        reply(b"\x19")
        # No new inspection or resolution, even after decoding the checkpoint.
        for answer in (b"\x0a", b"\x00\x01" + reach + cut, b"\x00\x00" + reach + cut,
                       b"\x00\x00" + reach + cut[:-1] + b"Y"):
            self.assertEqual(receive(8), fork)
            reply(answer)
        self.assertEqual(stream.read(1), b"")


if __name__ == "__main__":
    unittest.main()
