"""Authenticated local-game download using the existing Self-Host packager."""
import re, shutil, tempfile
from pathlib import Path
from http import HTTPStatus as S
from . import hosted_publish


def export(h, rb):
    if not rb.authenticated(h) or not rb.origin_ok(h):
        return rb.fail(h, 'Sign into the private Builder first')
    p = rb.json_body(h, 4096)
    if set(p) != {'key','expected_edit_revision','expected_saved_revision'} or any(not isinstance(v,str) for v in p.values()) or not re.fullmatch(r'hosted-[0-9a-f]{64}',p['key']) or any(not re.fullmatch(r'[0-9a-f]{64}',p[k]) for k in ('expected_edit_revision','expected_saved_revision')):
        raise ValueError('Refresh the saved draft before exporting')
    if not rb.HEAVY.acquire(False):
        return rb.fail(h,'Another Builder operation is running',S.CONFLICT)
    try:
        with tempfile.TemporaryDirectory(prefix='elite-windows-export-') as d:
            target=Path(d)/'game.elite'
            key=hosted_publish.make_package(p['key'],target,p['expected_edit_revision'],p['expected_saved_revision'])
            h.send_response(S.OK)
            h.send_header('Content-Type','application/zip')
            h.send_header('Content-Length',str(target.stat().st_size))
            h.send_header('Cache-Control','no-store')
            h.send_header('Content-Disposition','attachment; filename="Elite-Trivia.elite"')
            h.send_header('X-Elite-Game-Key',key)
            h.send_header('X-Elite-Saved-Revision',p['expected_saved_revision'])
            h.end_headers()
            with target.open('rb') as stream:shutil.copyfileobj(stream,h.wfile,1024*1024)
    finally:rb.HEAVY.release()
