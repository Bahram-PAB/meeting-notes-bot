#!/usr/bin/env python3
"""Drive inbox -> Gemini transcript + summary -> Telegram (summary + .docx)."""
import base64, glob, json, os, shutil, subprocess, sys, tempfile, time

import requests

GEMINI = "https://generativelanguage.googleapis.com"
DRIVE = "https://www.googleapis.com/drive/v3"
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
CHUNK = int(os.environ.get("CHUNK_SECONDS", "1200"))
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "2"))
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".ogg", ".opus", ".flac", ".amr", ".3gp", ".aiff", ".aif", ".caf", ".webm"}
RETRY_STATUS = (429, 500, 502, 503, 504, 529)


def log(*a):
    print(*a, flush=True)


def is_audio(name, mime):
    return mime.startswith("audio/") or os.path.splitext(name)[1].lower() in AUDIO_EXT


def split_text(text, limit=4000):
    out = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        out.append(text[:cut].rstrip())
        text = text[cut:].lstrip("\n")
    if text.strip():
        out.append(text)
    return out


def req(method, url, attempts=5, base=10, **kw):
    kw.setdefault("timeout", 300)
    last = None
    for i in range(attempts):
        try:
            r = requests.request(method, url, **kw)
            if r.status_code not in RETRY_STATUS:
                return r
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = type(e).__name__
        if i < attempts - 1:
            time.sleep(base * (i + 1))
    raise RuntimeError(f"request failed: {last}")


# ---------- Drive ----------

def drive_headers():
    from google.auth.transport.requests import Request as GAuthRequest
    from google.oauth2 import service_account

    raw = os.environ["GDRIVE_SA_JSON"].strip()
    info = json.loads(raw if raw.startswith("{") else base64.b64decode(raw).decode())
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/drive"])
    creds.refresh(GAuthRequest())
    return {"Authorization": f"Bearer {creds.token}"}


def list_inbox(h, folder):
    r = req("GET", f"{DRIVE}/files", headers=h, params={
        "q": f"'{folder}' in parents and trashed = false",
        "fields": "files(id,name,mimeType)", "pageSize": 200, "orderBy": "createdTime"})
    r.raise_for_status()
    return r.json().get("files", [])


def subfolder(h, parent, name):
    q = (f"'{parent}' in parents and name = '{name}' and "
         "mimeType = 'application/vnd.google-apps.folder' and trashed = false")
    r = req("GET", f"{DRIVE}/files", headers=h, params={"q": q, "fields": "files(id)"})
    fs = r.json().get("files", [])
    if fs:
        return fs[0]["id"]
    r = req("POST", f"{DRIVE}/files", headers=h, json={
        "name": name, "parents": [parent], "mimeType": "application/vnd.google-apps.folder"})
    r.raise_for_status()
    return r.json()["id"]


def move(h, fid, from_id, to_id):
    r = req("PATCH", f"{DRIVE}/files/{fid}", headers=h, params={
        "addParents": to_id, "removeParents": from_id, "fields": "id"}, json={})
    r.raise_for_status()


def download(h, fid, path):
    for i in range(4):
        try:
            with requests.get(f"{DRIVE}/files/{fid}", headers=h, params={"alt": "media"}, stream=True, timeout=600) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            return path
        except requests.RequestException:
            if i == 3:
                raise
            time.sleep(5 * (i + 1))


# ---------- audio ----------

def normalize(src, out):
    """Any recorder format -> mono 16 kHz mp3 (small upload, one mime type)."""
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vn",
                    "-ac", "1", "-ar", "16000", "-b:a", "32k", out], check=True)


def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path], text=True)
    return float(out.strip())


def split_audio(src, seconds):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-f", "segment",
                    "-segment_time", str(seconds), "-c", "copy",
                    os.path.join(os.path.dirname(src), "part%03d.mp3")], check=True)
    return sorted(glob.glob(os.path.join(os.path.dirname(src), "part*.mp3")))


# ---------- Gemini ----------

TRANSCRIBE_PROMPT = (
    "این بخش {i} از {n} یک فایل صوتی ضبط‌شده از یک جلسه کاری فارسی است. "
    "کل گفتگو را کامل، دقیق و کلمه‌به‌کلمه به فارسی روان رونویسی کن. "
    "هیچ جمله‌ای را خلاصه، کوتاه یا حذف نکن. نام‌ها و اصطلاحات تخصصی را درست بنویس. "
    "اگر بخشی نامفهوم بود همان‌جا با [...] نشان بده. "
    "خروجی فقط متن رونویسی باشد؛ هیچ مقدمه، عنوان یا توضیحی اضافه نکن."
)

SUMMARY_PROMPT = """متن رونویسی یک جلسه کاری در ادامه آمده است. آن را تحلیل کن و خروجی را فقط به فارسی و در قالب زیر بنویس. بدون هیچ مقدمه یا توضیح اضافه. بدون علامت‌های مارک‌داون مثل * و #.

خلاصه جلسه
حداکثر ۵ جمله درباره موضوع جلسه و نتیجه کلی.

نکات کلیدی
- بین ۵ تا ۱۰ نکته مهم و مشخص

تصمیم‌ها و اقدامات
- [ ] کار مشخص — مسئول (اگر گفته شده) — مهلت (اگر گفته شده)

موضوعات باز
- فقط مواردی که بدون تصمیم یا پاسخ مانده‌اند؛ اگر موردی نیست این بخش را ننویس.

قواعد: اعداد را با ارقام فارسی بنویس. چیزی از خودت اضافه نکن و فقط بر اساس متن بنویس. اگر نام یا عددی در متن ناواضح است، همان‌طور بنویس.

متن رونویسی:
"""


def g_upload(path, key):
    size = os.path.getsize(path)
    r = req("POST", f"{GEMINI}/upload/v1beta/files", headers={
        "x-goog-api-key": key, "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(size),
        "Content-Type": "application/json"},
        json={"file": {"display_name": "audio", "mime_type": "audio/mp3"}})
    if r.status_code != 200:
        raise RuntimeError(f"upload start {r.status_code}: {r.text[:200]}")
    url = r.headers["X-Goog-Upload-URL"]
    last = None
    for i in range(4):
        with open(path, "rb") as f:
            r = requests.put(url, headers={
                "x-goog-api-key": key, "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
                "Content-Length": str(size)}, data=f, timeout=600)
        if r.status_code == 200:
            break
        last = f"{r.status_code}: {r.text[:120]}"
        time.sleep(5 * (i + 1))
    else:
        raise RuntimeError(f"upload failed {last}")
    info = r.json()["file"]
    name, state, uri = info["name"], info.get("state"), info.get("uri")
    for _ in range(180):
        if state == "ACTIVE":
            return name, uri
        if state == "FAILED":
            raise RuntimeError("gemini file FAILED")
        time.sleep(2)
        j = req("GET", f"{GEMINI}/v1beta/{name}", headers={"x-goog-api-key": key}).json()
        state, uri = j.get("state"), j.get("uri", uri)
    raise RuntimeError("gemini file stuck in PROCESSING")


def g_generate(parts, key, max_tokens=65536):
    cfg = {"maxOutputTokens": max_tokens, "temperature": 0.2}
    if MODEL.startswith("gemini-2.5"):
        cfg["thinkingConfig"] = {"thinkingBudget": 0}
    r = req("POST", f"{GEMINI}/v1beta/models/{MODEL}:generateContent",
            headers={"x-goog-api-key": key},
            json={"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg},
            timeout=900)
    if r.status_code != 200:
        raise RuntimeError(f"gemini {r.status_code}: {r.text[:200]}")
    cand = r.json()["candidates"][0]
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", [])
                   if "text" in p and not p.get("thought"))
    return text.strip(), cand.get("finishReason")


def transcribe(path, i, n, key):
    name, uri = g_upload(path, key)
    try:
        text, finish = g_generate([
            {"file_data": {"mime_type": "audio/mp3", "file_uri": uri}},
            {"text": TRANSCRIBE_PROMPT.format(i=i, n=n)}], key)
        if not text:
            raise RuntimeError(f"empty transcript (finish={finish})")
        return text
    finally:
        try:
            requests.delete(f"{GEMINI}/v1beta/{name}",
                            headers={"x-goog-api-key": key}, timeout=30)
        except Exception:
            pass


def transcript_for(audio_path, key, workdir):
    norm = os.path.join(workdir, "norm.mp3")
    normalize(audio_path, norm)
    dur = duration(norm)
    parts = [norm] if dur <= CHUNK else split_audio(norm, CHUNK)
    return "\n\n".join(transcribe(p, i, len(parts), key) for i, p in enumerate(parts, 1))


# ---------- Telegram ----------

def tg_api(method, data, files_path=None):
    tok, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    url = f"https://api.telegram.org/bot{tok}/{method}"
    last = None
    for i in range(4):
        try:
            if files_path:
                with open(files_path, "rb") as fh:
                    r = requests.post(url, data={"chat_id": chat, **data},
                                      files={"document": (os.path.basename(files_path), fh)}, timeout=180)
            else:
                r = requests.post(url, data={"chat_id": chat, **data}, timeout=60)
            if r.status_code == 200:
                return r
            last = f"{r.status_code}: {r.text[:150]}"
        except requests.RequestException as e:
            last = type(e).__name__
        time.sleep(5 * (i + 1))
    raise RuntimeError(f"telegram {method} failed: {last}")


def tg_send(text):
    for chunk in split_text(text):
        tg_api("sendMessage", {"text": chunk})


def tg_doc(path, name, caption):
    tg_api("sendDocument", {"caption": caption, "document": name}, files_path=path)


# ---------- docx ----------

def make_docx(paragraphs, path, title):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Tahoma"
    st.font.size = Pt(12)
    rpr = st.element.get_or_add_rPr()
    rpr.get_or_add_rFonts().set(qn("w:cs"), "Tahoma")
    rpr.append(OxmlElement("w:rtl"))
    st.element.get_or_add_pPr().append(OxmlElement("w:bidi"))
    st.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    doc.add_paragraph(title)
    for para in paragraphs:
        if para.strip():
            doc.add_paragraph(para.strip())
    doc.save(path)


# ---------- pipeline ----------

def process(f, h):
    key = os.environ["GEMINI_API_KEY"]
    stem = os.path.splitext(f["name"])[0]
    work = tempfile.mkdtemp()
    try:
        src = os.path.join(work, "input" + os.path.splitext(f["name"])[1].lower())
        download(h, f["id"], src)
        transcript = transcript_for(src, key, work)
        summary, finish = g_generate([{"text": SUMMARY_PROMPT + transcript}], key, max_tokens=8192)
        if not summary:
            raise RuntimeError(f"empty summary (finish={finish})")
        tg_send(f"{stem}\n\n{summary}")
        docx_path = os.path.join(work, "transcript.docx")
        make_docx(transcript.split("\n\n"), docx_path, stem)
        tg_doc(docx_path, f"{stem}.docx", "متن کامل رونویسی")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def selftest():
    key = os.environ["GEMINI_API_KEY"]
    g = req("GET", f"{GEMINI}/v1beta/models", headers={"x-goog-api-key": key}, params={"pageSize": 200})
    log("models_http", g.status_code, "" if g.status_code == 200 else g.text[:200])
    models = g.json().get("models", []) if g.status_code == 200 else []
    names = sorted(m["name"].split("/")[-1] for m in models
                   if "generateContent" in m.get("supportedGenerationMethods", []))
    log("models:", ", ".join(names)[:1200])
    skip = ("image", "tts", "live", "audio", "embedding", "native")
    pick = next((n for n in names if n == MODEL), None) or \
        next((n for n in names if "flash" in n and not any(s in n for s in skip)), None)
    log("pick:", pick)
    if pick:
        rr = req("POST", f"{GEMINI}/v1beta/models/{pick}:generateContent",
                 headers={"x-goog-api-key": key},
                 json={"contents": [{"role": "user", "parts": [{"text": "فقط بنویس: سلام"}]}],
                       "generationConfig": {"maxOutputTokens": 100, "temperature": 0}})
        if rr.status_code == 200:
            log("gen_http 200 finish=", rr.json()["candidates"][0].get("finishReason"))
        else:
            log("gen_http", rr.status_code, rr.text[:300])
    log("ffmpeg:", subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.splitlines()[0][:40])


def main():
    if os.environ.get("SELFTEST") == "1":
        selftest()
        return
    for k in ("GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
              "GDRIVE_SA_JSON", "GDRIVE_FOLDER_ID"):
        if not os.environ.get(k):
            raise SystemExit(f"missing secret: {k}")

    h = drive_headers()
    inbox = os.environ["GDRIVE_FOLDER_ID"]
    files = list_inbox(h, inbox)
    audio = [f for f in files
             if f.get("mimeType") != "application/vnd.google-apps.folder"
             and is_audio(f["name"], f.get("mimeType", ""))]
    if not audio:
        log("no new audio")
        return

    done_id = subfolder(h, inbox, "done")
    failed_id = None
    ok = failed = 0
    for f in audio[:MAX_PER_RUN]:
        try:
            process(f, h)
            move(h, f["id"], inbox, done_id)
            ok += 1
            log(f"processed id={f['id'][:8]}")
        except Exception as e:
            failed += 1
            log(f"failed id={f['id'][:8]}: {type(e).__name__}: {str(e)[:180]}")
            try:
                if failed_id is None:
                    failed_id = subfolder(h, inbox, "failed")
                move(h, f["id"], inbox, failed_id)
                tg_send("پردازش یک فایل صوتی ناموفق بود و به پوشه failed در درایو منتقل شد.\n"
                        f"({os.path.splitext(f['name'])[0]})")
            except Exception as e2:
                log(f"failed-handling error: {type(e2).__name__}")
    log(f"STATS ok={ok} failed={failed} pending={max(0, len(audio) - ok - failed)}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
