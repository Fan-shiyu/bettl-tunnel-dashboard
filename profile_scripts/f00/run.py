"""Execute isolated F-00 investigation items."""
import argparse,json,traceback
from core import Investigation,OUT,read_csv
import priorities
ORDER=['suite','priorities','switch','classes','failures','indicators','incidents','tests','pumps','longs','ventilation','finalize']
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--item',choices=ORDER);parser.add_argument('--all',action='store_true');args=parser.parse_args()
    p=Investigation();priorities.setup(p)
    for key,description,value in [('FAILURE','Strict and broad are investigative defaults','PLC comes priority 1-4; compare broad'),('INDICATOR','Pairing and ladder are alternatives, no final model','pairing comparison baseline'),('MERGE','Incident gap sensitivity, no final tolerance','0;10;60;300 seconds'),('MINIMUM','Duration threshold sensitivity, no final minimum','0;60;300 seconds'),('CAP','Unknown ends remain unknown; finite duration caps are sensitivity only','none;168;24 hours'),('TEST','Test outcome first before next start and cap','2 hours default;0.5;6 sensitivity'),('PRIORITY','Priority switch denominators include PLC 0 and 12 only','5% default;1%;10% sensitivity')]:
        p.assumption('A-F00-'+key,description,'F-00',value)

    try:
        for item in ORDER if args.all else [args.item]:
            print('Starting '+item,flush=True)
            module=priorities if item in ORDER[:5] else __import__('episodes' if item in ['indicators','incidents','longs'] else 'equipment' if item in ['tests','pumps','ventilation'] else 'delivery')
            getattr(module,item)(p)
            print('Completed '+item,flush=True)
    except Exception:
        (OUT/'execution_error.log').write_text(traceback.format_exc().replace(chr(8212),','),encoding='utf-8');raise
    finally:p.close()
if __name__=='__main__':main()
