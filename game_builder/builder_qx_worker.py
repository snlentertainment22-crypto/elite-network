"""Bounded subprocess for large CFB operations; trusted staff files only."""
import sys, json, copy, resource
from pathlib import Path

def main():
    resource.setrlimit(resource.RLIMIT_AS,(1152*1024**2,1152*1024**2))
    resource.setrlimit(resource.RLIMIT_CPU,(360,390))
    resource.setrlimit(resource.RLIMIT_FSIZE,(600*1024**2,600*1024**2))
    from . import sheet_qx_export as e, sheet_qx_template as t, sheet_qx_font as f
    mode, source, output, settings_path, font = sys.argv[1:]
    source,output=Path(source),Path(output)
    if mode=='extract':
        tools=Path(__file__).with_name('qx_import_tools')
        sys.path.insert(0,str(tools))
        import elite_step49c_media_mapping as extractor
        extractor.run(source,tools/'qx_engine.py',output)
        return
    if mode=='master':
        # Accept only the locally tested master. Keep the older master on disk.
        from . import saved_qx_export as saved
        if saved.sha(source)!=saved.MASTER_SHA256:raise ValueError('Select the exact verified MASTER ELITE TEMPLATE 56C3.qx')
        # Validate the approved layout; no fixed-offset normalization.
        import shutil
        _, parser, slides=f.parse(source); groups=f.groups(parser,slides)
        for slot,label in t.DEFAULTS.items():
            text=parser.resolve(parser.resolve(groups[slot][0]['Slide+m_question'])['TextItem+m_text'])
            if text.splitlines()[1]!=label:raise ValueError('Select the verified 56C3 master')
        col=parser.resolve(groups['R4Q6'][1]['Slide+m_slideItems'])
        for ref in parser.resolve(col['_items'])[:col['_size']]:
            item=parser.resolve(ref)
            if isinstance(item,dict) and item.get('_class')=='IQLib.TextShape' and parser.resolve(item.get('_text')) in ('First & Last Name','First & Last'):
                raise ValueError('Old Final Wager graphic remains')
        shutil.copyfile(source,output)
        return
    if mode in ('saved-export','sheet-export-56c3'):
        from . import saved_qx_export as saved
        settings=json.loads(Path(settings_path).read_text(encoding='utf-8'))
        print(json.dumps(saved.build_saved(source,output,settings['rows'],font,settings.get('selections',[]),settings.get('pictures',{}),settings.get('movie'))))
        return
    if mode!='export':raise ValueError('Invalid worker operation')
    settings=json.loads(Path(settings_path).read_text(encoding='utf-8'))
    rows=e.clean_rows(settings['rows'])
    t.normalize_master(source)
    e.qx_engine.build_full_game(source,output,copy.deepcopy(rows))
    t.transform(output,remove=True)
    e.verify_export(output,rows)
    n,w=f.apply(output,rows,Path(font)) if font else (0,[])
    e.verify_export(output,rows)
    print(json.dumps({'font_changes':n,'font_enabled':bool(font),'warnings':w[:12],'warning_count':len(w),'manual':[x['slot'] for x in rows if x['special']]}))
if __name__=='__main__':main()
