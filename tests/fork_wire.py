"""Exercise the Hub's native Places calls against scripted management replies."""

from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
GENERATION = 41


def build_caller(work):
    # Compile a test entry alongside the actual Hub module. The temporary
    # Program grants only Clock and the Places handle: no secrets or network.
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
    # Only a package's own main may take the grants its manifest declares.
    server = (hub / "main.hirsel").read_text()
    (hub / "main.hirsel").write_text(server.replace("pub fn main(", "pub fn serve_main(", 1))
    manifest = hub / "hirsel.hdata"
    source = manifest.read_text()
    library = source[:source.index("    program:")]
    manifest.write_text(library.replace("sources: [", 'sources: [("fork_wire.hirsel", "main"), ', 1) + """\
    program: Some(Program(grants: Some([Clock, Places(parameter: "sessions", class: "sessions")]))),
)
""")
    binary = work / "caller"
    subprocess.run([
        "hirsel", "build", "lash_hub", "--frozen", "--compile-timeout", "30m",
        "--approve", "sha256:52b1886fc5d4df1fd6787d23e673b39377ac2c44be17aebc39a99dc6eeaa05e4",
        "-o", binary,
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
                [binary], pass_fds=[caller.fileno()],
                env={"HIRSEL_PLACES": f"{caller.fileno()}:{GENERATION}"},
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
            self.assertEqual(frame[:9], bytes([tag]) + word(GENERATION))
            return frame[9:]

        def reply(data):
            peer.sendall(field(data))

        # The runtime's trailer names the one tenant prefix. The physical cut has
        # a nonzero boundary and a distinct 32-byte root commitment.
        tail = word(0) + word(1) + field(b"\x01a") + bytes(9)
        cut = word(123) + word(9) + bytes(4) + b"\x02" + word(6) * 6 + b"X" * 32
        source = field(b"\x01a\x04root")
        destination = field(b"\x01a\x03arm")
        birth = field(b"parent")
        reach = field(b"child") + field(b"/place/child/hirsel")

        self.assertEqual(receive(15), source + tail)
        reply(b"\x00" + birth + word(3) + b"\x00")
        resolve = receive(7)
        prefix = source + birth + b"\x01" + word(17) + b"\x00"
        ticket = resolve[len(prefix) + 8:len(prefix) + 24]
        self.assertEqual(len(ticket), 16)
        self.assertEqual(resolve, prefix + field(ticket) + tail)
        reply(b"\x19")  # lost confirmation
        self.assertEqual(receive(7), resolve)
        reply(b"\x00" + cut)

        fork = receive(8)
        # A fork is its own operation, not a repeat of the resolution.
        step = fork[-len(tail) - 16:-len(tail)]
        self.assertNotEqual(step, ticket)
        offset = len(destination)
        size = int.from_bytes(fork[offset:offset + 8], "little")
        seed = fork[offset + 8:offset + 8 + size]
        for part in (b"scripted", b"root", b"reader"):
            self.assertIn(part, seed)
        self.assertEqual(fork, destination + field(seed) + source + birth
                         + b"\x03" + cut + field(step) + tail)
        reply(b"\x19")
        # No new inspection or resolution, even after decoding the checkpoint.
        for answer in (b"\x0a", b"\x00\x01" + reach + cut, b"\x00\x00" + reach + cut,
                       b"\x00\x00" + reach + cut[:-1] + b"Y"):
            self.assertEqual(receive(8), fork)
            reply(answer)
        self.assertEqual(stream.read(1), b"")


if __name__ == "__main__":
    unittest.main()
