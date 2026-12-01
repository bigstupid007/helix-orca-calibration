"""Narrow live Moonraker file publication and history reads for Phase 3."""

from hashlib import sha256
from http.client import HTTPConnection
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import secrets
import subprocess
from urllib.parse import quote, urlencode

from integration.phase3.history import FILE_SUFFIX, HISTORY_LIMIT, MAX_FILE_SIZE, STORE_LIMIT


STORAGE_PATH = "/server/files/config/helixscreen/plugin-data/orcacal.json"
SCHEMA = "helix-orca-temperature/v3"
PRINT_STATS = "printer/objects/query?print_stats&idle_timeout&extruder=target&heater_bed=target"
IDLE = {"standby", "complete", "cancelled"}
MAX_RESPONSE = 512 * 1024


class MoonrakerError(RuntimeError):
    pass


class PrinterBusy(MoonrakerError):
    pass


class Voron:
    def __init__(self, host, hostname, version):
        address = IPv4Address(host)
        if not address.is_private or address.is_loopback or address.is_link_local:
            raise ValueError("Use the qualified Voron LAN address.")
        self.host, self.hostname, self.version = str(address), hostname, version

    def _request(self, method, path, max_bytes, body=None, headers=None):
        connection = HTTPConnection(self.host, 7125, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            if response.status not in (200, 201):
                raise MoonrakerError(f"Moonraker {path.split('?')[0]} returned HTTP {response.status}.")
            data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise MoonrakerError("Moonraker response exceeded the Phase 3 bound.")
            return data
        finally:
            connection.close()

    def _get(self, path):
        return json.loads(self._request("GET", "/" + path, MAX_RESPONSE))["result"]

    def status(self, idle=False):
        server = self._get("server/info")
        printer = self._get("printer/info")
        if (
            server["moonraker_version"] != self.version
            or printer["hostname"] != self.hostname
            or server["klippy_state"] != "ready"
            or server["klippy_connected"] is not True
            or server["failed_components"]
        ):
            raise MoonrakerError("The qualified Voron is unavailable.")
        snapshot = self._get(PRINT_STATS)["status"]
        if idle:
            queue = self._get("server/job_queue/status")
            if (
                snapshot["print_stats"]["state"] not in IDLE or snapshot["idle_timeout"]["state"] != "Idle"
                or snapshot["extruder"]["target"] != 0 or snapshot["heater_bed"]["target"] != 0
                or queue["queued_jobs"]
            ):
                raise PrinterBusy("The Voron is busy, heating, or has a queued job.")
        return snapshot["print_stats"]

    def history(self):
        return self._get(f"server/history/list?limit={HISTORY_LIMIT}&order=desc")

    def gcode_responses(self):
        return self._get(f"server/gcode_store?count={STORE_LIMIT}")

    def klippy_log(self, start=None):
        request_range = "bytes=-4096" if start is None else f"bytes={start}-"
        connection = HTTPConnection(self.host, 7125, timeout=5)
        try:
            connection.request("GET", "/server/files/logs/klippy.log", headers={"Range": request_range})
            result = connection.getresponse()
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", result.getheader("Content-Range") or "")
            if result.status != 206 or not match:
                raise MoonrakerError("Klipper's bounded work log range is unavailable.")
            first, last, total = map(int, match.groups())
            if (start is not None and first != start) or not first <= last < total or (
                last - first + 1 > MAX_RESPONSE
            ):
                raise MoonrakerError("Klipper's work log range broke continuity.")
            data = result.read(MAX_RESPONSE + 1)
            if len(data) != last - first + 1:
                raise MoonrakerError("Klipper returned a truncated work log range.")
            return first, data
        finally:
            connection.close()

    def job(self, uid):
        return self._get("server/history/job?" + urlencode({"uid": uid}))["job"]

    def metadata(self, filename):
        return self._get("server/files/metadata?" + urlencode({"filename": filename}))

    def spool(self):
        return self._get("server/spoolman/spool_id")["spool_id"]

    def config_sha256(self):
        config = self._get("printer/objects/query?configfile")["status"]["configfile"]["config"]
        encoded = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        return sha256(encoded).hexdigest()

    def file(self, filename):
        if not FILE_SUFFIX.fullmatch(filename):
            raise ValueError("Expected the qualified Phase 3 basename.")
        return self._request("GET", "/server/files/gcodes/" + quote(filename), MAX_FILE_SIZE)

    def screen(self):
        storage = json.loads(self._request("GET", STORAGE_PATH, 256 * 1024))
        return storage.get("phase3_temperature")

    def event(self, state):
        event = json.dumps(state, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        path = Path(__file__).with_name("agent-event.mjs")
        subprocess.run(["node", str(path), self.host], input=event, timeout=9, check=True)

    def upload_only(self, filename, content):
        match = FILE_SUFFIX.fullmatch(filename)
        digest = sha256(content).hexdigest()
        if not match or match[1] != digest or not 0 < len(content) <= MAX_FILE_SIZE:
            raise ValueError("Expected the qualified, hash-named Phase 3 G-code.")
        # A distinct basename is mandatory even if someone staged identical bytes.
        if any(row.get("path") == filename for row in self._get("server/files/list?root=gcodes")):
            raise MoonrakerError("The target file already exists. No upload attempted.")
        boundary = "phase3-" + secrets.token_hex(16)
        fields = {"root": "gcodes", "print": "false", "checksum": digest}
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("ascii")
            for name, value in fields.items()
        ]
        parts.append(
            (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
             "Content-Type: application/octet-stream\r\n\r\n").encode("ascii") + content
        )
        parts.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
        data = self._request("POST", "/server/files/upload", MAX_RESPONSE, b"".join(parts), {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
        # Moonraker's multipart UploadHandler writes the receipt at the top
        # level. Its JSON-RPC/query endpoints use the usual result envelope.
        reply = json.loads(data)
        item = reply["item"]
        if (
            item["path"] != filename or item["root"] != "gcodes" or item["size"] != len(content)
            or reply["print_started"] is not False or reply["print_queued"] is not False
        ):
            raise MoonrakerError("Moonraker did not confirm the exact upload-only artifact.")
        return reply
