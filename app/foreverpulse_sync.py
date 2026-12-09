"""ForeverPulse scan sync.

Watches the WoW SavedVariables file. A newer scan is uploaded to the
worker. The merged realm Lua file is pulled back into the addon folder.
The addon's error log is sent to the worker as well.
Double-clicking the exe is enough: the worker address and app id are built in.
"""

import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import quote

import requests

try:
	import pystray
	from PIL import Image, ImageDraw
except Exception:
	pystray = None
	Image = None

APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ForeverPulse")
LOG_PATH = os.path.join(APP_DIR, "sync.log")
QUEUE_PATH = os.path.join(APP_DIR, "error_queue.json")
SV_NAMES = ("ForeverPulse.lua",)
ADDON_NAMES = ("ForeverPulse",)
CONFIG_PATH = os.path.join(APP_DIR, "sync.json")
# Same Cloudflare Worker and R2 bucket as FlipForever / AHTracker (flipforever-sync).
WORKER_URL = "https://flipforever-sync.flipforever.workers.dev"
# Public app id. The worker checks this header, then the payload schema and timestamp.
CLIENT_KEY = "ForeverPulseCloudData"
CLOUD_FILE = os.path.join("Modules", "Economy", "CloudData.lua")
GITHUB_URL = "https://github.com/UncleHaze/ForeverPulse_Companion_App/releases"
DEFAULT_ROOTS = [
	os.path.join(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)", "World of Warcraft", "_forever_"),
	os.path.join(os.environ.get("ProgramFiles") or r"C:\Program Files", "World of Warcraft", "_forever_"),
]

config = {}
state = {"etag": "", "realm": "", "busy": False, "detail": "", "synced_at": 0, "icon": None, "last_error": ""}
watch = {"observer": None}
stop_event = threading.Event()


def ensure_config():
	os.makedirs(APP_DIR, exist_ok=True)
	data = {}
	if os.path.isfile(CONFIG_PATH):
		try:
			with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
				loaded = json.load(handle)
			if isinstance(loaded, dict):
				data = loaded
		except (OSError, json.JSONDecodeError):
			data = {}
	data["workerUrl"] = WORKER_URL
	data["publicBase"] = WORKER_URL
	data["secret"] = CLIENT_KEY
	if not isinstance(data.get("installId"), str) or not data.get("installId"):
		data["installId"] = uuid.uuid4().hex
	if not isinstance(data.get("sentErrors"), list):
		data["sentErrors"] = []
	if not isinstance(data.get("savedVariables"), str):
		data["savedVariables"] = ""
	if not isinstance(data.get("addonDir"), str):
		data["addonDir"] = ""
	if not isinstance(data.get("welcomed"), bool):
		data["welcomed"] = False
	if "startWithWindows" not in data:
		data["startWithWindows"] = True
	with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
		json.dump(data, handle, indent=2)
		handle.write("\n")
	config.clear()
	config.update(data)


def save_config():
	os.makedirs(APP_DIR, exist_ok=True)
	with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
		json.dump(config, handle, indent=2)
		handle.write("\n")


def log(message):
	os.makedirs(APP_DIR, exist_ok=True)
	line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + message
	try:
		with open(LOG_PATH, "a", encoding="utf-8") as handle:
			handle.write(line + "\n")
	except OSError:
		return


def note_error(message):
	state["last_error"] = message
	log(message)
	refresh_status()


def unescape_lua(value):
	out = []
	i = 0
	while i < len(value):
		char = value[i]
		if char == "\\" and i + 1 < len(value):
			nxt = value[i + 1]
			out.append({"n": "\n", "r": "", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
			i += 2
		else:
			out.append(char)
			i += 1
	return "".join(out)


def saved_under(root):
	account = os.path.join(root, "WTF", "Account")
	if not os.path.isdir(account):
		return []
	found = []
	for name in os.listdir(account):
		folder = os.path.join(account, name, "SavedVariables")
		if not os.path.isdir(folder):
			continue
		for filename in SV_NAMES:
			path = os.path.join(folder, filename)
			if os.path.isfile(path):
				found.append(path)
	return found


def choose_saved(paths):
	unique = []
	seen = set()
	for path in paths:
		if not path or not os.path.isfile(path):
			continue
		key = os.path.normcase(os.path.abspath(path))
		if key in seen:
			continue
		seen.add(key)
		unique.append(path)
	for filename in SV_NAMES:
		matches = [path for path in unique if os.path.basename(path).lower() == filename.lower()]
		if matches:
			matches.sort(key=lambda path: os.path.getmtime(path), reverse=True)
			return matches[0]
	return ""


def find_saved_variables():
	found = []
	chosen = config.get("savedVariables") or ""
	if chosen:
		folder = os.path.dirname(chosen)
		for filename in SV_NAMES:
			path = os.path.join(folder, filename)
			if os.path.isfile(path):
				found.append(path)
		if os.path.isfile(chosen):
			found.append(chosen)
	for root in DEFAULT_ROOTS:
		found.extend(saved_under(root))
	return choose_saved(found)


def wow_root_from_saved(saved_path):
	root = saved_path
	for _ in range(5):
		root = os.path.dirname(root)
	return root


def addon_dirs_for(saved_path):
	root = wow_root_from_saved(saved_path)
	folder = os.path.join(root, "Interface", "AddOns", "ForeverPulse")
	return [folder]


def addon_dir_for(saved_path):
	return addon_dirs_for(saved_path)[0]


def remember_saved(path):
	config["savedVariables"] = path
	config["addonDir"] = addon_dir_for(path)
	save_config()


def pick_folder():
	import tkinter
	from tkinter import filedialog, messagebox
	window = tkinter.Tk()
	window.withdraw()
	try:
		window.attributes("-topmost", True)
	except tkinter.TclError:
		pass
	folder = filedialog.askdirectory(title="Select your World of Warcraft _forever_ folder", parent=window)
	window.destroy()
	if not folder:
		return ""
	found = saved_under(folder) or saved_under(os.path.join(folder, "_forever_"))
	if not found:
		messagebox.showinfo(
			"ForeverPulse Sync",
			"That folder has no ForeverPulse.lua yet. Log into WoW once, then choose the _forever_ folder again.",
		)
		return ""
	found.sort(key=lambda item: os.path.getmtime(item), reverse=True)
	path = found[0]
	remember_saved(path)
	start_watch(path)
	threading.Thread(target=sync_once, args=(path,), daemon=True).start()
	return path


def matching_brace(text, open_at):
	depth = 0
	in_string = False
	escape = False
	i = open_at
	while i < len(text):
		char = text[i]
		if in_string:
			if escape:
				escape = False
			elif char == "\\":
				escape = True
			elif char == '"':
				in_string = False
		else:
			if char == '"':
				in_string = True
			elif char == "{":
				depth += 1
			elif char == "}":
				depth -= 1
				if depth == 0:
					return i
		i += 1
	return len(text) - 1


REALM_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+){2,8}$")


def top_level_tables(body):
	found = []
	depth = 0
	in_string = False
	escape = False
	i = 0
	while i < len(body):
		char = body[i]
		if in_string:
			if escape:
				escape = False
			elif char == "\\":
				escape = True
			elif char == '"':
				in_string = False
			i += 1
			continue
		if char == '"':
			in_string = True
			i += 1
			continue
		if char == "{":
			if depth == 1:
				window = body[max(0, i - 160):i]
				key_match = re.search(r'\["((?:\\.|[^"\\])*)"\]\s*=\s*$', window)
				if key_match:
					key = unescape_lua(key_match.group(1))
					end = matching_brace(body, i)
					found.append((key, body[i:end + 1]))
					i = end + 1
					continue
			depth += 1
		elif char == "}":
			depth -= 1
		i += 1
	return found


def field_number(body, field):
	match = re.search(r'(?:\["' + field + r'"\]|\b' + field + r')\s*=\s*(nil|-?\d+)', body)
	if not match or match.group(1) == "nil":
		return None
	return int(match.group(1))


def brace_children(body):
	children = []
	depth = 0
	in_string = False
	escape = False
	start = None
	i = 0
	while i < len(body):
		char = body[i]
		if in_string:
			if escape:
				escape = False
			elif char == "\\":
				escape = True
			elif char == '"':
				in_string = False
			i += 1
			continue
		if char == '"':
			in_string = True
			i += 1
			continue
		if char == "{":
			if depth == 1:
				start = i
			depth += 1
		elif char == "}":
			depth -= 1
			if depth == 1 and start is not None:
				children.append(body[start:i + 1])
				start = None
		i += 1
	return children


RETAIN_SECONDS = 604800
DAY_SECONDS = 86400
HOUR_SECONDS = 3600
MAX_SNAPSHOTS = 100000
CHUNK_OVER = 10000
CHUNK_SIZE = 8000


def downsample_points(points, now):
	cutoff = now - RETAIN_SECONDS
	recent = now - DAY_SECONDS
	points.sort(key=lambda row: row["t"])
	deduped = []
	for row in points:
		if row["t"] < cutoff:
			continue
		if deduped and deduped[-1]["t"] == row["t"]:
			deduped[-1] = row
		else:
			deduped.append(row)
	fresh = []
	hourly = {}
	for row in deduped:
		if row["t"] >= recent:
			fresh.append(row)
		else:
			bucket = row["t"] // HOUR_SECONDS
			have = hourly.get(bucket)
			if have is None or row["t"] >= have["t"]:
				hourly[bucket] = row
	old = list(hourly.values())
	old.sort(key=lambda row: row["t"])
	return old + fresh


def snapshots_from(chunk, now):
	snapshots = []
	for item in re.finditer(r'\["(\d+)(?::\d+){0,3}"\]\s*=\s*\{|\[(\d+)\]\s*=\s*\{', chunk):
		item_id = int(item.group(1) or item.group(2))
		item_start = chunk.find("{", item.start())
		item_end = matching_brace(chunk, item_start)
		body = chunk[item_start:item_end + 1]
		history_at = re.search(r'(?:\["h"\]|\bh)\s*=\s*\{', body)
		if not history_at:
			continue
		history_start = body.find("{", history_at.start())
		history = body[history_start:matching_brace(body, history_start) + 1]
		points = []
		for snap_body in brace_children(history):
			seen_at = field_number(snap_body, "t")
			price = field_number(snap_body, "p")
			if seen_at is None or price is None or price < 1:
				continue
			qty = field_number(snap_body, "q")
			points.append({
				"t": seen_at,
				"p": price,
				"q": 0 if qty is None else qty,
			})
		for row in downsample_points(points, now):
			snapshots.append({
				"id": item_id,
				"t": row["t"],
				"p": row["p"],
				"q": row["q"],
			})
	return snapshots


def saved_text(path):
	with open(path, "r", encoding="utf-8", errors="replace") as handle:
		return handle.read()


def find_table(text, key, start=0):
	"""Returns the body of the first ["key"] = { ... } table, braces included."""
	if not text:
		return ""
	pattern = re.compile(r'(?:\["' + re.escape(key) + r'"\]|\b' + re.escape(key) + r')\s*=\s*\{')
	match = pattern.search(text, start)
	if not match:
		return ""
	open_at = text.find("{", match.start())
	if open_at < 0:
		return ""
	return text[open_at:matching_brace(text, open_at) + 1]


def economy_body(text):
	"""The ForeverPulseDB.economy table of the SavedVariables file."""
	body = find_table(text, "ForeverPulseDB")
	if not body:
		return ""
	nested = find_table(body, "economy")
	return nested or body


def field_string(body, field):
	match = re.search(r'(?:\["' + field + r'"\]|\b' + field + r')\s*=\s*"((?:\\.|[^"\\])*)"', body)
	if not match:
		return ""
	return unescape_lua(match.group(1))


def parse_realms(path):
	text = saved_text(path)
	scope = economy_body(text)
	active = field_string(scope, "activeRealmKey")
	if active and not REALM_RE.match(active):
		active = ""
	body = find_table(scope, "realms")
	payloads = []
	if not body:
		return payloads, active
	for key, chunk in top_level_tables(body):
		if not REALM_RE.match(key):
			continue
		stamp = re.search(r'(?:\["latestTimestamp"\]|latestTimestamp)\s*=\s*(\d+)', chunk)
		if not stamp:
			stamp = re.search(r'(?:\["lastScan"\]|lastScan)\s*=\s*(\d+)', chunk)
		if not stamp:
			continue
		latest = int(stamp.group(1))
		payloads.append({
			"realmKey": key,
			"latestTimestamp": latest,
			"snapshots": snapshots_from(chunk, int(time.time())),
		})
	return payloads, active


def entry_hash(entry):
	raw = "|".join([str(entry.get("t") or 0), entry.get("kind") or "", entry.get("msg") or ""])
	return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def saved_errors(path, sent):
	"""New errors from ForeverPulseDB.errors, oldest first. Sent hashes are skipped."""
	body = find_table(saved_text(path), "ForeverPulseDB")
	errors = find_table(body, "errors") if body else ""
	list = []
	if not errors:
		return list
	for chunk in brace_children(errors):
		message = field_string(chunk, "msg")
		if not message:
			continue
		entry = {
			"t": field_number(chunk, "t") or 0,
			"kind": field_string(chunk, "kind")[:24],
			"msg": message[:400],
			"stack": field_string(chunk, "stack")[:400],
			"ver": field_string(chunk, "ver")[:32],
			"char": field_string(chunk, "char")[:32],
			"realm": field_string(chunk, "realm")[:64],
			"loc": field_string(chunk, "loc")[:64],
		}
		entry["hash"] = entry_hash(entry)
		if entry["hash"] in sent:
			continue
		list.append(entry)
	return list


def load_queue():
	if not os.path.isfile(QUEUE_PATH):
		return []
	try:
		with open(QUEUE_PATH, "r", encoding="utf-8") as handle:
			data = json.load(handle)
	except (OSError, json.JSONDecodeError):
		return []
	if not isinstance(data, list):
		return []
	return [row for row in data if isinstance(row, dict) and row.get("msg")]


def save_queue(rows):
	os.makedirs(APP_DIR, exist_ok=True)
	seen = set()
	kept = []
	for row in rows:
		key = row.get("hash") or entry_hash(row)
		if key in seen:
			continue
		seen.add(key)
		kept.append(row)
	try:
		with open(QUEUE_PATH, "w", encoding="utf-8") as handle:
			json.dump(kept[-200:], handle)
	except OSError:
		return


def post_errors(entries):
	base = (config.get("workerUrl") or "").rstrip("/")
	secret = config.get("secret") or ""
	if not base or not secret:
		return "fail"
	payload = {
		"app": "foreverpulse",
		"version": entries[0].get("ver") or "",
		"installId": config.get("installId") or "",
		"entries": entries,
	}
	raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
	try:
		response = requests.post(base + "/logs", data=gzip.compress(raw), timeout=30, headers={
			"Content-Type": "application/json",
			"Content-Encoding": "gzip",
			"X-AH-Sync-Secret": secret,
		})
	except requests.RequestException as err:
		log("POST /logs -> " + err.__class__.__name__ + ": " + str(err))
		return "fail"
	detail = (response.text or "").replace("\n", " ")[:140]
	log("POST /logs -> " + str(response.status_code) + " " + detail)
	if response.status_code in (200, 201, 409):
		return "ok"
	return "fail"


def send_errors(path=None):
	"""Sends every new error. A failed batch stays in error_queue.json for the next try."""
	path = path or config.get("savedVariables") or find_saved_variables()
	queue = load_queue()
	pending = {}
	for row in queue:
		pending[row.get("hash") or entry_hash(row)] = row
	if path and os.path.isfile(path):
		for entry in saved_errors(path, set(config.get("sentErrors") or [])):
			pending[entry["hash"]] = entry
	if not pending:
		return "skip"
	rows = list(pending.values())[:100]
	log("Sending " + str(len(rows)) + " error and crash entries...")
	result = "ok"
	for start in range(0, len(rows), 50):
		batch = rows[start:start + 50]
		if post_errors(batch) != "ok":
			result = "fail"
			break
		sent = list(config.get("sentErrors") or [])
		for entry in batch:
			sent.append(entry["hash"])
			pending.pop(entry["hash"], None)
		config["sentErrors"] = sent[-400:]
		save_config()
	save_queue(list(pending.values()))
	if result == "ok":
		log("Error and crash log sent")
	return result


def cloud_stamp(realm):
	base = (config.get("publicBase") or "").rstrip("/")
	if not base or not realm:
		return 0
	url = base + "/" + quote(realm + ".lua", safe="")
	try:
		response = requests.head(url, timeout=20, allow_redirects=True)
	except requests.RequestException as err:
		log("HEAD " + realm + ".lua -> " + err.__class__.__name__ + ": " + str(err))
		return 0
	log("HEAD " + realm + ".lua -> " + str(response.status_code))
	if response.status_code == 404:
		return 0
	if response.status_code >= 400:
		return 0
	header = response.headers.get("X-Latest-Timestamp") or response.headers.get("x-amz-meta-latesttimestamp") or "0"
	try:
		return int(header)
	except ValueError:
		return 0


def split_payload(payload):
	"""Returns one payload, or several in time order when there are over CHUNK_OVER snapshots.

	Chunks never split one scan timestamp. Each chunk except the last carries its own
	newest timestamp, so the worker accepts them in order and a failed chunk resumes
	from where the cloud stopped.
	"""
	snaps = sorted(payload.get("snapshots") or [], key=lambda row: row["t"])
	if len(snaps) <= CHUNK_OVER:
		return [payload]
	chunks = []
	current = []
	i = 0
	while i < len(snaps):
		j = i
		while j < len(snaps) and snaps[j]["t"] == snaps[i]["t"]:
			j += 1
		group = snaps[i:j]
		if current and len(current) + len(group) > CHUNK_SIZE:
			chunks.append(current)
			current = []
		current.extend(group)
		i = j
	if current:
		chunks.append(current)
	parts = []
	for index, chunk in enumerate(chunks):
		newest = chunk[-1]["t"]
		if index == len(chunks) - 1:
			latest = max(payload["latestTimestamp"], newest)
		else:
			latest = newest
		parts.append({
			"realmKey": payload["realmKey"],
			"latestTimestamp": latest,
			"snapshots": chunk,
		})
	return parts


def upload_all(payload):
	parts = split_payload(payload)
	if len(parts) == 1:
		return upload(parts[0])
	log(payload["realmKey"] + " is large. Sending " + str(len(parts)) + " chunks.")
	for index, part in enumerate(parts):
		result = upload(part, " chunk " + str(index + 1) + "/" + str(len(parts)))
		if result != "ok":
			return result
	return "ok"


def upload(payload, label=""):
	url = (config.get("workerUrl") or "").rstrip("/") + "/upload"
	secret = config.get("secret") or ""
	realm = payload.get("realmKey") or ""
	count = len(payload.get("snapshots") or [])
	log("Uploading " + realm + label + " (" + str(count) + " snapshots)...")
	if not config.get("workerUrl") or not secret:
		note_error("POST /upload -> missing worker URL or secret")
		return "fail"
	raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
	body = gzip.compress(raw)
	try:
		response = requests.post(url, data=body, timeout=60, headers={
			"Content-Type": "application/json",
			"Content-Encoding": "gzip",
			"X-AH-Sync-Secret": secret,
		})
	except requests.RequestException as err:
		note_error("POST /upload -> " + err.__class__.__name__ + ": " + str(err))
		return "fail"
	detail = (response.text or "").replace("\n", " ")[:180]
	log("POST /upload -> " + str(response.status_code) + " " + detail)
	if response.status_code in (200, 409):
		return "ok"
	note_error("POST /upload -> " + str(response.status_code) + " " + detail)
	if response.status_code == 401:
		return "denied"
	return "fail"


def lua_url(realm):
	base = (config.get("publicBase") or "").rstrip("/")
	return base + "/" + quote(realm + ".lua", safe="")


def cloud_lua_for_addon(body: bytes) -> bytes:
	"""R2 stores FlipForever_CloudData; ForeverPulse reads ForeverPulse_CloudData."""
	try:
		text = body.decode("utf-8")
	except UnicodeDecodeError:
		return body
	prefix = "FlipForever_CloudData="
	if text.startswith(prefix):
		text = "ForeverPulse_CloudData=" + text[len(prefix):]
	return text.encode("utf-8")


def pull(realm):
	if not realm or not config.get("publicBase"):
		return "skip", ""
	saved = config.get("savedVariables") or find_saved_variables()
	if not saved:
		return "skip", ""
	folders = addon_dirs_for(saved)
	folders = [folder for folder in folders if os.path.isdir(folder)]
	if not folders:
		log("GET " + realm + ".lua -> addon folder not found")
		return "nodir", ""
	headers = {}
	etag = state.setdefault("etags", {}).get(realm) or ""
	if etag:
		headers["If-None-Match"] = etag
	try:
		response = requests.get(lua_url(realm), headers=headers, timeout=60)
	except requests.RequestException as err:
		reason = "GET " + realm + ".lua -> " + err.__class__.__name__ + ": " + str(err)
		log(reason)
		return "fail", reason
	log("GET " + realm + ".lua -> " + str(response.status_code))
	if response.status_code == 304:
		return "ok", ""
	if response.status_code != 200 or not response.content:
		detail = (response.text or "").replace("\n", " ")[:180]
		reason = "GET " + realm + ".lua -> " + str(response.status_code) + " " + detail
		log(reason)
		return "fail", reason
	for folder in folders:
		target = os.path.join(folder, CLOUD_FILE)
		try:
			os.makedirs(os.path.dirname(target), exist_ok=True)
		except OSError:
			pass
		temp = target + ".tmp"
		with open(temp, "wb") as handle:
			handle.write(cloud_lua_for_addon(response.content))
		os.replace(temp, target)
		log("Wrote " + target)
	state.setdefault("etags", {})[realm] = response.headers.get("ETag") or ""
	return "ok", ""


def refresh_status():
	icon = state.get("icon")
	if not icon:
		return
	icon.title = status_text()
	try:
		icon.update_menu()
	except Exception:
		pass


def file_signature(path):
	try:
		info = os.stat(path)
	except OSError:
		return None
	return (info.st_mtime_ns, info.st_size)


def sync_once(path=None):
	if state["busy"]:
		return
	state["busy"] = True
	refresh_status()
	try:
		path = path or config.get("savedVariables") or find_saved_variables()
		if not path or not os.path.isfile(path):
			state["detail"] = "nofile"
			log("No ForeverPulse.lua found")
			return
		log("Found " + os.path.basename(path) + " " + path)
		if path != config.get("savedVariables"):
			remember_saved(path)
		signature = file_signature(path)
		payloads, active = parse_realms(path)
		if not payloads and not active:
			state["detail"] = "noscan"
			note_error("No realmKey in " + os.path.basename(path) + ". Scan, then /reload.")
			return
		if active:
			state["realm"] = active
		elif payloads:
			state["realm"] = payloads[0]["realmKey"]
		log("Active realm " + (state.get("realm") or "(none)") + ", " + str(len(payloads)) + " realm keys")
		worst = ""
		for payload in payloads:
			remote = cloud_stamp(payload["realmKey"])
			if payload["latestTimestamp"] <= remote:
				log(payload["realmKey"] + " is already current")
				continue
			newer = [row for row in payload["snapshots"] if row["t"] > remote]
			if len(newer) > MAX_SNAPSHOTS:
				log(payload["realmKey"] + " trimmed from " + str(len(newer)) + " to " + str(MAX_SNAPSHOTS) + " newest snapshots")
				newer.sort(key=lambda row: row["t"], reverse=True)
				newer = newer[:MAX_SNAPSHOTS]
			payload["snapshots"] = newer
			if not payload["snapshots"]:
				log(payload["realmKey"] + " has no snapshots newer than the cloud")
				continue
			log(payload["realmKey"] + " sending " + str(len(payload["snapshots"])) + " snapshots newer than " + str(remote))
			uploaded = upload_all(payload)
			if uploaded == "denied":
				worst = "denied"
			elif uploaded != "ok" and worst != "denied":
				worst = "offline"
		if worst == "":
			state["checked_signature"] = signature
		result, reason = "skip", ""
		if state.get("realm"):
			result, reason = pull(state["realm"])
		if worst == "denied":
			state["detail"] = "denied"
			return
		if worst == "offline" or result == "fail":
			state["detail"] = "offline"
			cause = state.get("last_error") or reason or "no response"
			log("Couldn't reach the cloud: " + cause)
			if not state.get("last_error"):
				state["last_error"] = "Couldn't reach the cloud: " + cause
			return
		if result == "nodir":
			state["detail"] = "nodir"
			note_error("Addon folder not found for Modules\\Economy\\CloudData.lua")
			return
		state["last_error"] = ""
		state["detail"] = "ok"
		state["synced_at"] = time.time()
		try:
			send_errors(path)
		except Exception as err:
			log("Error log upload skipped: " + str(err))
	finally:
		state["busy"] = False
		refresh_status()


def start_watch(path):
	if not path or not os.path.isfile(path):
		return
	try:
		from watchdog.observers import Observer
		from watchdog.events import FileSystemEventHandler
	except ImportError:
		return

	class Handler(FileSystemEventHandler):
		def __init__(self):
			self.timer = None

		def on_modified(self, event):
			self.queue(getattr(event, "src_path", ""))

		def on_created(self, event):
			self.queue(getattr(event, "src_path", ""))

		def on_moved(self, event):
			self.queue(getattr(event, "dest_path", "") or getattr(event, "src_path", ""))

		def queue(self, src):
			if os.path.basename(src).lower() not in ("foreverpulse.lua",):
				return
			if self.timer:
				self.timer.cancel()
			self.timer = threading.Timer(3.0, sync_once, args=(src,))
			self.timer.daemon = True
			self.timer.start()

	old = watch.get("observer")
	if old:
		old.stop()
		old.join(timeout=3)
	observer = Observer()
	observer.schedule(Handler(), os.path.dirname(path), recursive=False)
	observer.start()
	watch["observer"] = observer


def pull_loop():
	while not stop_event.is_set():
		if stop_event.wait(60):
			break
		realm = state.get("realm") or ""
		if not realm:
			path = config.get("savedVariables") or ""
			if path and os.path.isfile(path):
				_, active = parse_realms(path)
				if active:
					realm = active
					state["realm"] = realm
		path = config.get("savedVariables") or ""
		if path and os.path.isfile(path) and not state["busy"]:
			if file_signature(path) != state.get("checked_signature"):
				log("Poll found a changed " + os.path.basename(path) + ". Checking for a new scan.")
				sync_once(path)
				continue
		if realm and not state["busy"]:
			result, reason = pull(realm)
			if result == "ok":
				state["detail"] = "ok"
				state["synced_at"] = time.time()
			elif result == "fail":
				state["detail"] = "offline"
				cause = reason or "no response"
				log("Couldn't reach the cloud: " + cause)
				state["last_error"] = "Couldn't reach the cloud: " + cause
			elif result == "nodir":
				state["detail"] = "nodir"
			refresh_status()


def ago(when):
	seconds = max(0, int(time.time() - when))
	if seconds < 45:
		return "just now"
	if seconds < 3600:
		return str(max(1, seconds // 60)) + "m ago"
	if seconds < 86400:
		return str(max(1, seconds // 3600)) + "h ago"
	return str(max(1, seconds // 86400)) + "d ago"


def status_text():
	if state.get("busy"):
		return "Syncing…"
	detail = state.get("detail") or ""
	realm = (state.get("realm") or "").replace(" - ", "-")
	if detail == "denied":
		return "Cloud rejected the app id"
	if detail == "offline":
		return "Couldn't reach the cloud"
	if detail == "nodir":
		return "ForeverPulse addon folder not found"
	saved = config.get("savedVariables") or ""
	if not saved or not os.path.isfile(saved):
		return "Select your WoW _forever_ folder"
	if state.get("synced_at") and realm:
		return "Synced " + ago(state["synced_at"]) + " · " + realm
	if realm:
		return "Waiting for a scan · " + realm
	return "Waiting for a scan"


def startup_link():
	appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
	return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "ForeverPulse Sync.lnk")


def startup_enabled():
	return os.path.isfile(startup_link())


def app_launch():
	if getattr(sys, "frozen", False):
		return sys.executable, ""
	pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
	target = pythonw if os.path.isfile(pythonw) else sys.executable
	return target, '"' + os.path.abspath(__file__) + '"'


def set_startup(enabled):
	link = startup_link()
	if not enabled:
		if os.path.isfile(link):
			os.remove(link)
		return
	os.makedirs(os.path.dirname(link), exist_ok=True)
	target, args = app_launch()
	if getattr(sys, "frozen", False):
		workdir = os.path.dirname(target)
	else:
		workdir = os.path.dirname(os.path.abspath(__file__))
	env = os.environ.copy()
	env["FF_LINK"] = link
	env["FF_TARGET"] = target
	env["FF_ARGS"] = args
	env["FF_WORKDIR"] = workdir
	command = (
		"$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:FF_LINK); "
		"$s.TargetPath = $env:FF_TARGET; "
		"$s.Arguments = $env:FF_ARGS; "
		"$s.WorkingDirectory = $env:FF_WORKDIR; "
		"$s.WindowStyle = 7; "
		"$s.Description = 'ForeverPulse Sync'; "
		"$s.Save()"
	)
	flags = {}
	if os.name == "nt":
		flags["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
	subprocess.run(["powershell", "-NoProfile", "-Command", command], env=env, check=False, **flags)


def asset_path(name):
	base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
	return os.path.join(base, name)


def tray_image():
	path = asset_path("foreverpulse.png")
	if os.path.isfile(path):
		image = Image.open(path).convert("RGBA")
		resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)
		return image.resize((64, 64), resample)
	image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
	draw = ImageDraw.Draw(image)
	draw.ellipse((4, 4, 60, 60), fill=(212, 175, 55, 255))
	draw.ellipse((18, 18, 46, 46), fill=(90, 62, 16, 255))
	draw.ellipse((26, 26, 38, 38), fill=(232, 204, 96, 255))
	return image


def run_tray():
	def quit_app(icon, _item):
		stop_event.set()
		observer = watch.get("observer")
		if observer:
			observer.stop()
		icon.stop()

	def choose(_icon, _item):
		pick_folder()

	def sync_now(_icon, _item):
		path = config.get("savedVariables") or find_saved_variables()
		threading.Thread(target=sync_once, args=(path,), daemon=True).start()

	def send_log(_icon, _item):
		threading.Thread(target=send_errors, daemon=True).start()

	def toggle_startup(icon, _item):
		enabled = not startup_enabled()
		set_startup(enabled)
		config["startWithWindows"] = enabled
		save_config()
		icon.update_menu()

	menu = pystray.Menu(
		pystray.MenuItem(lambda _item: status_text(), None, enabled=False),
		pystray.MenuItem(lambda _item: state.get("last_error") or "", None, enabled=False, visible=lambda _item: bool(state.get("last_error"))),
		pystray.Menu.SEPARATOR,
		pystray.MenuItem("Sync Now", sync_now),
		pystray.MenuItem("Send Error Log Now", send_log),
		pystray.MenuItem("Select WoW _forever_ Folder", choose),
		pystray.MenuItem("Start with Windows", toggle_startup, checked=lambda _item: startup_enabled()),
		pystray.MenuItem("Quit", quit_app),
	)
	icon = pystray.Icon("ForeverPulseSync", tray_image(), "ForeverPulse Sync", menu)

	def setup(ready):
		state["icon"] = ready
		ready.visible = True
		ready.title = status_text()
		if not config.get("welcomed"):
			ready.notify("ForeverPulse Sync is running in your system tray!", "ForeverPulse Sync")
			config["welcomed"] = True
			save_config()

	def tick_status():
		while not stop_event.is_set():
			if stop_event.wait(30):
				break
			refresh_status()

	threading.Thread(target=tick_status, daemon=True).start()
	icon.run(setup=setup)


def apply_startup_preference():
	if config.get("startWithWindows", True):
		set_startup(True)
	else:
		set_startup(False)


def main():
	ensure_config()
	apply_startup_preference()
	log("ForeverPulse Sync started")
	path = find_saved_variables()
	if path:
		remember_saved(path)
		start_watch(path)
		threading.Thread(target=sync_once, args=(path,), daemon=True).start()
	threading.Thread(target=pull_loop, daemon=True).start()
	if pystray and Image:
		run_tray()
		return
	while not stop_event.is_set():
		time.sleep(1)


if __name__ == "__main__":
	main()
