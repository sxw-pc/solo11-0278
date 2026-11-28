import argparse,json
from pathlib import Path
from . import MODULES
from .retention import SEAL
from .store import connect,replay,many

def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=[*MODULES,'compile','cold','demo','replay','report'])
    parser.add_argument('--db',default='demo.sqlite')
    parser.add_argument('--fixture')
    parser.add_argument('--label')
    parser.add_argument('--volume',default='volume-a')
    parser.add_argument('--epoch',type=int,default=1)
    parser.add_argument('--limit',type=int)
    parser.add_argument('--fixed',action='store_true')
    parser.add_argument('--unavailable',nargs='*',default=[])
    parser.add_argument('--seal',default=SEAL)
    args=parser.parse_args(argv)
    if args.command=='replay':
        result=replay(args.db)
    else:
        db=connect(args.db)
        if args.command=='report':result=many(db,'SELECT * FROM events ORDER BY seq')
        elif args.command=='compile':
            if not args.label or args.limit is None:parser.error('--label and --limit required')
            result=MODULES['recovery'].run(db,dict(event_id=f"cli-compile-{args.label}",op='compile',
                label=args.label,volume=args.volume,epoch=args.epoch,unavailable=args.unavailable,
                seal=args.seal,limit=args.limit,fixed=args.fixed))
        elif args.command=='cold':
            labels=[args.label] if args.label else [r['label'] for r in db.execute('SELECT label FROM recovery_orders ORDER BY label')]
            result={label:MODULES['recovery'].run(db,dict(event_id=f'cli-cold-{label}',op='open',label=label)) for label in labels}
            if args.label:result=result[args.label]
        elif args.command=='demo':
            result=[]
            for index,name in enumerate(MODULES):
                path=Path('fixtures')/f'{name}-normal.json'
                commands=json.loads(path.read_text(encoding='utf-8'))
                result.append({'fixture':str(path),'results':[MODULES[name].run(db,x) for x in commands]})
                path=Path('fixtures/path.json')
                if index==2 and path.exists():
                    commands=json.loads(path.read_text(encoding='utf-8'))
                    result.append({'fixture':str(path),'results':[MODULES[x['subsystem']].run(db,x['payload']) for x in commands]})
            for name in MODULES:
                path=Path('fixtures')/f'{name}-failure.json'
                commands=json.loads(path.read_text(encoding='utf-8'))
                result.append({'fixture':str(path),'results':[MODULES[name].run(db,x) for x in commands]})
        else:
            if not args.fixture:parser.error('--fixture required')
            commands=json.loads(Path(args.fixture).read_text(encoding='utf-8'))
            result=[MODULES[args.command].run(db,x) for x in commands]
        db.close()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if args.command=='replay' and not result['verified']:raise SystemExit(2)

if __name__=='__main__':main()
