"""Delete an imported Builder copy only, never a separately published live package."""
import os, secrets, shutil
from pathlib import Path
from contextlib import closing
from . import hosted_review as review, hosted_sessions as sessions, hosted_drafts as drafts


def delete(key,title,revision):
    if not isinstance(key,str) or not review.KEY.fullmatch(key):raise ValueError('Invalid hosted draft key')
    raw=review.current()/'hosted-media'
    if raw.is_symlink():raise ValueError('Invalid private media directory')
    trash=None;folder=None;committed=False;size=0
    try:
        with sessions.db() as event_db:
            if event_db.execute("SELECT 1 FROM events WHERE draft_key=? AND status!='ended'",(key,)).fetchone():raise ValueError('End the active local event before deleting this game.')
            row=review.records(key);detail=review.detail(key)
            if title!=row['title'] or revision!=detail['saved_state']['revision']:raise ValueError('Game changed. Refresh and confirm deletion again.')
            folder=review.edit_folder(row)
            if folder.parent!=raw.resolve() or folder.name!=key:raise ValueError('Invalid game folder')
            for base,dirs,files in os.walk(folder,followlinks=False):
                if any((Path(base)/n).is_symlink() for n in dirs+files):raise ValueError('Linked media found; deletion refused')
                size+=sum((Path(base)/n).stat().st_size for n in files)
            trash=folder.parent/('.delete-'+secrets.token_hex(16))
            with closing(drafts.db_connection(review.active_db_path())) as db:
                db.execute('BEGIN IMMEDIATE')
                try:
                    folder.rename(trash)
                    if db.execute('DELETE FROM hosted_game_drafts WHERE draft_key=?',(key,)).rowcount!=1:raise ValueError('Game no longer exists')
                    db.commit();committed=True
                except BaseException:
                    db.rollback()
                    if not committed and trash.exists():trash.rename(folder)
                    raise
    finally:
        if committed and trash is not None:
            try:shutil.rmtree(trash)
            except OSError:return {'ok':True,'bytes_removed':0,'warning':'Game removed from list; storage cleanup failed. Administrator cleanup required.'}
    return {'ok':True,'bytes_removed':size}
