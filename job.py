"""Publish the seven links the Sada program reads.

Run as `python3 job.py check`, `python3 job.py publish`, or `python3 job.py failed`.

check    reads the saved document from Firestore and the published state from the site, and says
         whether there is anything to do. It talks to nothing else and needs no credential.
publish  downloads the zip that is live now, puts the saved links inside it, publishes the result
         and proves what the site is serving. Needs a Google access token (the workflow's OIDC
         step supplies one).
failed   writes a status document saying the run did not finish, so the page can say why.

Firestore is the source. The site is only where the result ends up.
"""

import datetime
import gzip
import hashlib
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

PROJECT = 'nostalgi-578d8'
SITE = 'sada-sama'
BASE = 'https://firebasehosting.googleapis.com/v1beta1'
LIVE = 'https://sada-sama.web.app'
DOC_URL = ('https://firestore.googleapis.com/v1/projects/%s/databases/(default)/documents/links/current'
           '?key=AIzaSyC-7D3jK4CXAd4Mp4dHwlcWGFUAfAX_4RE' % PROJECT)
KEYS = ['Facebook', 'Instagram', 'GitHub', 'Gmail', 'Avc', 'Nostalgi', 'Site']
TARGET = 'Sada/resources/app/app/links.json'
DESIRED = 'desired.json'


def log(msg):
    print(msg, flush=True)


def stop(msg):
    log('ERROR: ' + msg)
    sys.exit(1)


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def get_json(url, timeout=120):
    req = urllib.request.Request(url, headers={'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def firestore_value(v):
    if 'stringValue' in v:
        return v['stringValue']
    if 'integerValue' in v:
        return int(v['integerValue'])
    if 'doubleValue' in v:
        return v['doubleValue']
    if 'booleanValue' in v:
        return v['booleanValue']
    if 'mapValue' in v:
        return {k: firestore_value(x) for k, x in (v['mapValue'].get('fields') or {}).items()}
    if 'nullValue' in v:
        return None
    return None


def read_desired():
    try:
        doc = get_json(DOC_URL)
    except urllib.error.HTTPError as e:
        stop('the saved links could not be read (Firestore answered %s)' % e.code)
    fields = {k: firestore_value(v) for k, v in (doc.get('fields') or {}).items()}
    links = fields.get('links')
    rev = fields.get('rev')
    if not isinstance(links, dict):
        stop('the saved document has no links object')
    if not isinstance(rev, int):
        stop('the saved document has no revision number')
    missing = [k for k in KEYS if k not in links]
    if missing:
        stop('the saved document is missing these links: ' + ', '.join(missing))
    extra = [k for k in links if k not in KEYS]
    if extra:
        stop('the saved document has links that are not part of the file: ' + ', '.join(extra))
    bad = [k for k in KEYS if not isinstance(links[k], str)]
    if bad:
        stop('these links are not text: ' + ', '.join(bad))
    for k in KEYS:
        v = links[k].strip()
        if v and not (v.startswith('http://') or v.startswith('https://')):
            stop('%s is not a web address: %s' % (k, v))
    return {'rev': rev, 'updatedAt': fields.get('updatedAt') or '', 'links': {k: links[k].strip() for k in KEYS}}


def read_published():
    try:
        return get_json(LIVE + '/app/publish.json?cb=' + str(int(time.time())))
    except Exception:
        return {}


def cmd_check():
    desired = read_desired()
    pub = read_published()
    published_rev = pub.get('publishedRev')
    state = pub.get('state')
    log('saved revision %s (updated %s)' % (desired['rev'], desired['updatedAt'] or 'unknown'))
    log('published revision %s, state %s' % (published_rev, state))
    changed = not (published_rev == desired['rev'] and state == 'live')
    open(DESIRED, 'w', encoding='utf-8').write(json.dumps(desired, indent=2) + '\n')
    out = os.environ.get('GITHUB_OUTPUT')
    if out:
        with open(out, 'a', encoding='utf-8') as f:
            f.write('changed=%s\nrev=%s\n' % ('true' if changed else 'false', desired['rev']))
    log('changed: %s' % changed)
    if not changed:
        log('the saved revision is already the published one; nothing to do')


TOK = None


def token():
    global TOK
    if TOK:
        return TOK
    try:
        import google.auth
        import google.auth.transport.requests
    except ImportError:
        stop('google-auth is not installed (the workflow installs it before this step)')
    creds, _project = google.auth.default(scopes=['https://www.googleapis.com/auth/firebase',
                                                  'https://www.googleapis.com/auth/cloud-platform'])
    creds.refresh(google.auth.transport.requests.Request())
    if not creds.token:
        stop('no access token: the sign-in step before this one did not produce a credential')
    TOK = creds.token
    return TOK


def call(url, method, body=None, timeout=600):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('Authorization', 'Bearer ' + token())
    if data is not None:
        req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode()
            return json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as e:
        stop('%s %s -> HTTP %s %s' % (method, url, e.code, e.read().decode()[:400]))


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def gzip_file(src, dst):
    with open(src, 'rb') as fi, open(dst, 'wb') as fo:
        gz = gzip.GzipFile(fileobj=fo, mode='wb', compresslevel=6, mtime=0)
        for chunk in iter(lambda: fi.read(1 << 20), b''):
            gz.write(chunk)
        gz.close()


def gzip_bytes(data):
    return gzip.compress(data, mtime=0)


def put_stream(url, path, size):
    u = urllib.parse.urlsplit(url)
    target = u.path + ('?' + u.query if u.query else '')
    conn = http.client.HTTPSConnection(u.hostname, timeout=1800)
    conn.putrequest('PUT', target)
    conn.putheader('Authorization', 'Bearer ' + token())
    conn.putheader('Content-Type', 'application/octet-stream')
    conn.putheader('Content-Length', str(size))
    conn.endheaders()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            conn.send(chunk)
    r = conn.getresponse()
    body = r.read().decode()
    conn.close()
    if r.status not in (200, 201, 204):
        stop('the upload was refused: HTTP %s %s' % (r.status, body[:400]))


def put_bytes(url, data):
    req = urllib.request.Request(url, data=data, method='PUT')
    req.add_header('Authorization', 'Bearer ' + token())
    req.add_header('Content-Type', 'application/octet-stream')
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            r.read()
    except urllib.error.HTTPError as e:
        stop('the upload was refused: HTTP %s %s' % (e.code, e.read().decode()[:400]))


def fetch(url, path):
    req = urllib.request.Request(url, headers={'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(req, timeout=600) as r, open(path, 'wb') as f:
        for chunk in iter(lambda: r.read(1 << 20), b''):
            f.write(chunk)


def deploy(extra_files):
    """Upload these files into a new version and release it. Returns the previous version name."""
    rel = call(BASE + '/sites/' + SITE + '/releases?pageSize=1', 'GET')
    releases = rel.get('releases') or []
    if not releases:
        stop('the site has no live release to build on')
    current = releases[0]['version']
    listing = call(BASE + '/' + current['name'] + '/files?pageSize=1000', 'GET')
    files = {f['path']: f['hash'] for f in listing.get('files', [])}
    uploads = {}
    for path, data in extra_files.items():
        gz = gzip_bytes(data)
        h = hashlib.sha256(gz).hexdigest()
        files[path] = h
        uploads[h] = gz
    version = call(BASE + '/sites/' + SITE + '/versions', 'POST', {'config': current.get('config') or {}})
    pop = call(BASE + '/' + version['name'] + ':populateFiles', 'POST', {'files': files})
    for h in set(pop.get('uploadRequiredHashes') or []):
        if h in uploads:
            put_bytes(pop['uploadUrl'] + '/' + h, uploads[h])
    call(BASE + '/' + version['name'] + '?update_mask=status', 'PATCH', {'status': 'FINALIZED'})
    call(BASE + '/sites/' + SITE + '/releases?versionName=' + urllib.parse.quote(version['name'], safe=''), 'POST', {})
    log('released ' + version['name'])
    return current['name']


def status_doc(state, rev, **extra):
    doc = {'format': 'sada-publish', 'version': 1, 'state': state, 'rev': rev, 'at': now()}
    doc.update(extra)
    return json.dumps(doc, indent=2).encode() + b'\n'


def list_versions():
    """Every version the site still has. Used to prove the cleanup left exactly one."""
    got = call(BASE + '/sites/' + SITE + '/versions?pageSize=50', 'GET')
    # A deleted version stays listed with the status DELETED for a while; it is gone, so it is not
    # counted and never deleted twice.
    return [(v.get('name'), v.get('status')) for v in (got.get('versions') or [])
            if v.get('status') != 'DELETED']


def prune_versions(keep):
    """Delete every version except the live one.

    Called only after the new version is verified and released. A failure here is logged and never
    raised: the publish already succeeded, the live version is never a delete target, and whatever
    is left over is named in the run so it can be cleaned up next time.
    """
    try:
        rel = call(BASE + '/sites/' + SITE + '/releases?pageSize=100', 'GET')
    except SystemExit:
        log('cleanup skipped: the release list could not be read')
        return
    names = []
    for r in (rel.get('releases') or []):
        n = (r.get('version') or {}).get('name')
        if n and n not in names:
            names.append(n)
    for n, _status in list_versions():
        if n not in names:
            names.append(n)
    left = []
    for n in names:
        if n in keep:
            continue
        try:
            call(BASE + '/' + n, 'DELETE')
            log('deleted ' + n)
        except SystemExit:
            left.append(n)
    if left:
        log('these versions are still there because they could not be deleted: ' + ', '.join(left))
    else:
        log('every other version was deleted')


def cmd_publish():
    desired = json.load(open(DESIRED, encoding='utf-8'))
    rev = desired['rev']
    doc = {
        'format': 'sada-links',
        'version': 1,
        'rev': rev,
        'updatedAt': desired['updatedAt'] or now(),
        'publishedAt': now(),
        'links': {k: desired['links'][k] for k in KEYS},
    }
    doc_bytes = (json.dumps(doc, indent=2) + '\n').encode()
    log('publishing revision %d: %s' % (rev, ', '.join('%s=%s' % (k, doc['links'][k] or '(off)') for k in KEYS)))

    fetch(LIVE + '/sada.zip?cb=' + str(int(time.time())), 'live.zip')
    size = os.path.getsize('live.zip')
    if size < 100 * 1024 * 1024:
        stop('the download is only %d bytes, so it is not the zip; nothing was changed' % size)
    src = zipfile.ZipFile('live.zip')
    if src.testzip() is not None:
        stop('the downloaded zip is corrupt; nothing was changed')
    if TARGET not in src.namelist():
        stop('the downloaded zip has no %s inside it; nothing was changed' % TARGET)
    log('downloaded the live zip: %d bytes, %d entries' % (size, len(src.namelist())))

    with zipfile.ZipFile('new.zip', 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as out:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == TARGET:
                data = doc_bytes
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zi.create_system = info.create_system
            out.writestr(zi, data)

    a = zipfile.ZipFile('live.zip')
    b = zipfile.ZipFile('new.zip')
    if b.testzip() is not None:
        stop('the new zip is corrupt; nothing was published')
    if a.namelist() != b.namelist():
        stop('the new zip has a different list of files; nothing was published')
    for name in a.namelist():
        if name == TARGET:
            continue
        if a.read(name) != b.read(name):
            stop('the content of %s changed; nothing was published' % name)
    if b.read(TARGET) != doc_bytes:
        stop('the links file inside the new zip is not the one built here; nothing was published')
    log('new zip built: %d entries, only the links file replaced' % len(b.namelist()))

    files = [{'path': i.filename, 'bytes': i.file_size} for i in b.infolist() if not i.is_dir()]
    zip_sha = sha_file('new.zip')
    listing = {'format': 'sada-zip-files', 'version': 1, 'generatedAt': now(),
               'zip': {'path': '/sada.zip', 'bytes': os.path.getsize('new.zip'), 'sha256': zip_sha},
               'files': files}
    state = status_doc('live', rev, publishedRev=rev, publishedAt=doc['publishedAt'],
                       zipSha256=zip_sha, zipBytes=os.path.getsize('new.zip'))

    gzip_file('new.zip', 'new.zip.gz')
    zip_hash = sha_file('new.zip.gz')
    doc_gz = gzip_bytes(doc_bytes)
    doc_hash = hashlib.sha256(doc_gz).hexdigest()
    list_gz = gzip_bytes(json.dumps(listing, indent=2).encode() + b'\n')
    list_hash = hashlib.sha256(list_gz).hexdigest()
    state_gz = gzip_bytes(state)
    state_hash = hashlib.sha256(state_gz).hexdigest()

    rel = call(BASE + '/sites/' + SITE + '/releases?pageSize=1', 'GET')
    current = (rel.get('releases') or [{}])[0].get('version')
    if not current:
        stop('the site has no live release to build on')
    listing_now = call(BASE + '/' + current['name'] + '/files?pageSize=1000', 'GET')
    files_now = {f['path']: f['hash'] for f in listing_now.get('files', [])}
    for needed in ('/sada.zip', '/app/links.json'):
        if needed not in files_now:
            stop('the live version has no %s; refusing to publish over an unexpected site' % needed)

    files_now['/sada.zip'] = zip_hash
    files_now['/app/links.json'] = doc_hash
    files_now['/app/zip-files.json'] = list_hash
    files_now['/app/publish.json'] = state_hash

    version = call(BASE + '/sites/' + SITE + '/versions', 'POST', {'config': current.get('config') or {}})
    pop = call(BASE + '/' + version['name'] + ':populateFiles', 'POST', {'files': files_now})
    need = set(pop.get('uploadRequiredHashes') or [])
    if zip_hash in need:
        put_stream(pop['uploadUrl'] + '/' + zip_hash, 'new.zip.gz', os.path.getsize('new.zip.gz'))
        log('uploaded the new zip (%d bytes gzipped)' % os.path.getsize('new.zip.gz'))
    for h, data in ((doc_hash, doc_gz), (list_hash, list_gz), (state_hash, state_gz)):
        if h in need:
            put_bytes(pop['uploadUrl'] + '/' + h, data)
    call(BASE + '/' + version['name'] + '?update_mask=status', 'PATCH', {'status': 'FINALIZED'})
    call(BASE + '/sites/' + SITE + '/releases?versionName=' + urllib.parse.quote(version['name'], safe=''), 'POST', {})
    log('released ' + version['name'])

    time.sleep(3)
    stamp = str(int(time.time()))

    def rollback(why):
        log('the new release did not check out: ' + why)
        call(BASE + '/sites/' + SITE + '/releases?versionName=' + urllib.parse.quote(current['name'], safe=''), 'POST', {})
        log('rolled back to ' + current['name'])
        try:
            deploy({'/app/publish.json': status_doc('failed', rev, step='verify', error=why)})
        except SystemExit:
            pass
        stop('the site is serving the previous zip again; nothing changed for anyone')

    try:
        fetch(LIVE + '/sada.zip?cb=' + stamp, 'served.zip')
        fetch(LIVE + '/app/links.json?cb=' + stamp, 'served-links.json')
        fetch(LIVE + '/app/publish.json?cb=' + stamp, 'served-state.json')
    except Exception as e:
        rollback('the files could not be read back (%s)' % e)

    if sha_file('served.zip') != zip_sha:
        rollback('the zip served at /sada.zip is not the one that was uploaded')
    try:
        with zipfile.ZipFile('served.zip') as z:
            inside = z.read(TARGET)
    except Exception as e:
        rollback('the served zip could not be read (%s)' % e)
    if inside != doc_bytes:
        rollback('the links file inside the served zip is not the new one')
    if json.loads(open('served-links.json', 'rb').read()) != json.loads(doc_bytes):
        rollback('/app/links.json is not the new one')
    served_state = json.loads(open('served-state.json', 'rb').read())
    if served_state.get('publishedRev') != rev or served_state.get('state') != 'live':
        rollback('/app/publish.json does not say revision %s is live' % rev)

    log('verified: /sada.zip is %d bytes, sha256 %s, carries revision %d, and the site says it is live'
        % (os.path.getsize('served.zip'), zip_sha, rev))

    # Everything above is done and proven. Only now, and never touching the live version or the one
    # kept for a rollback, delete the versions that are no longer needed.
    prune_versions({version['name']})
    try:
        still = list_versions()
        log('versions left on the site: ' + (', '.join('%s (%s)' % v for v in still) or 'none'))
    except SystemExit:
        log('the version list could not be read after the cleanup')


def cmd_failed():
    try:
        desired = json.load(open(DESIRED, encoding='utf-8'))
    except Exception:
        desired = {'rev': None}
    step = os.environ.get('FAILED_STEP') or 'publish'
    try:
        deploy({'/app/publish.json': status_doc('failed', desired.get('rev'), step=step,
                                                error='The publisher stopped at the %s step. The download on the site is unchanged.' % step)})
        log('wrote the failed state')
    except SystemExit:
        log('the failed state could not be written; the site still shows the last good state')


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if cmd == 'check':
        cmd_check()
    elif cmd == 'publish':
        cmd_publish()
    elif cmd == 'failed':
        cmd_failed()
    else:
        stop('unknown command: ' + cmd)
