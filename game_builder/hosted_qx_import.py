"""Private localhost-only QX import via the existing 49C/49D pipeline."""
import json, os, re, shutil, sqlite3, subprocess, sys, tempfile, threading
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path
from urllib.parse import unquote
from . import hosted_review as review
from . import hosted_drafts as drafts

MAX_BYTES=512*1024*1024
LOCK=threading.Lock()

def respond(h):
    def fail(message,status):
        h.close_connection=True
        return h._send_json({'ok':False,'error':message},status)
    if not review.allowed(h) or not review.same_origin(h) or h.headers.get('X-Elite-QX-Import')!='1' or h.headers.get('Content-Type')!='application/octet-stream' or h.headers.get('Transfer-Encoding'):
        return fail('Local same-origin QX import required.',HTTPStatus.FORBIDDEN)
    try:
        length=int(h.headers.get('Content-Length','0'))
        name=unquote(h.headers.get('X-Elite-QX-Filename',''),errors='strict')
        if not 0<length<=MAX_BYTES or not 4<len(name)<=180 or not name.lower().endswith('.qx') or name!=name.strip() or any(ord(c)<32 or c in '<>:"/\\|?*' for c in name) or name.startswith('.') or re.match(r'(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)',name):
            raise ValueError('Invalid QX filename or size (maximum 512 MiB).')
    except (ValueError,UnicodeError):return fail('Invalid QX filename or size (maximum 512 MiB).',HTTPStatus.BAD_REQUEST)
    if not LOCK.acquire(blocking=False):return fail('Another QX import is already running.',HTTPStatus.CONFLICT)
    try:
        db=Path(review.active_db_path()).resolve(strict=True)
        online=review.current() is not None
        if not online and not db.is_relative_to(review.PROJECT.resolve()):raise ValueError('Local project database required.')
        root=review.private_root()
        root.mkdir(exist_ok=True)
        if root.is_symlink():raise ValueError('Unsafe private media directory.')
        if online:
            if shutil.disk_usage(root).free<length+db.stat().st_size+128*1024**2 or shutil.disk_usage(tempfile.gettempdir()).free<length*4+128*1024**2:raise ValueError('Not enough private or temporary storage for this game.')
        elif shutil.disk_usage(root).free < length*4+db.stat().st_size+64*1024*1024:raise ValueError('Not enough free disk space to safely import this game.')
        tools=Path(__file__).with_name('qx_import_tools')
        with tempfile.TemporaryDirectory(prefix='.qx-import-',dir=None if online else root) as work:
            qx=Path(work)/name; out=Path(work)/'review'
            with qx.open('xb') as f:
                left=length
                while left:
                    block=h.rfile.read(min(left,1024*1024))
                    if not block:raise ValueError('Incomplete QX upload.')
                    f.write(block);left-=len(block)
            with qx.open('rb') as f:
                if f.read(8)!=bytes.fromhex('D0CF11E0A1B11AE1'):raise ValueError('Not a supported QX container.')
            command=([sys.executable,'-m','game_builder.builder_qx_worker','extract',str(qx),str(out),'',''] if online else [sys.executable,str(tools/'elite_step49c_media_mapping.py'),'--qx',str(qx),'--engine',str(tools/'qx_engine.py'),'--out',str(out)])
            proc=subprocess.run(command,cwd=review.PROJECT,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=240 if online else 300,env={**os.environ,'PYTHONUTF8':'1'})
            if proc.returncode:
                print('QX import extractor rejected file:',proc.stderr[-2000:])
                raise ValueError('QX extraction failed. Check that this is a completed game using the supported Elite template; see local server output.')
            manifest,_=drafts.load_review(out)
            if shutil.disk_usage(root).free < sum(a['size'] for a in manifest['assets'].values())+length+db.stat().st_size+128*1024**2:raise ValueError('Insufficient storage for extracted media and original QX.')
            backups=root/'database_backups';backups.mkdir(exist_ok=True)
            if backups.is_symlink():raise ValueError('Unsafe database backup directory.')
            backup=backups/('question_bank.before-step56a-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')+'.sqlite3')
            source=drafts.db_connection(db)
            try:
                with sqlite3.connect(backup) as dest:source.backup(dest)
            finally:source.close()
            result=drafts.import_review(out,db,root,original_qx=qx)
            result.pop('asset_directory',None)
            return h._send_json({'ok':True,'draft':result})
    except subprocess.TimeoutExpired:return fail('QX extraction timed out; no draft published.',HTTPStatus.REQUEST_TIMEOUT)
    except ValueError as e:return fail(str(e),HTTPStatus.BAD_REQUEST)
    except (OSError,sqlite3.Error,KeyError):return fail('Local QX import unavailable. Check local server and storage.',HTTPStatus.SERVICE_UNAVAILABLE)
    finally:LOCK.release()
