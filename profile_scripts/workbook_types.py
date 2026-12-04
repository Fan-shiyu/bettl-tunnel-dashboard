"""Record original Excel cell types without exposing cell values."""
import csv
import json
from collections import Counter
from pathlib import Path
import openpyxl

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'profile_output'


def main():
    schema=json.loads((OUT/'schema.json').read_text(encoding='utf-8'))
    inventory=list(csv.DictReader((OUT/'01_inventory.csv').open(encoding='utf-8-sig')))
    sheets=json.loads((OUT/'workbook_sheets.json').read_text(encoding='utf-8'))
    evidence=[]
    for entry in inventory:
        if entry['format']!='xlsx':continue
        book=openpyxl.load_workbook(ROOT/entry['path'],read_only=True,data_only=True)
        for i,sheet in enumerate(book):
            dataset=entry['dataset']+f'_sheet_{i}'
            definition=next(s for s in sheets if s['dataset']==dataset)
            counts=[Counter() for _ in definition['columns']]
            for row in sheet.iter_rows(min_row=2,values_only=True):
                if not any(v is not None for v in row):continue
                for j,value in enumerate(row):
                    if value is not None:counts[j][type(value).__name__]+=1
            cols=[]
            for j,name in enumerate(definition['columns']):
                col=next(c for c in schema[dataset]['columns'] if c['column']==name)
                col['source_excel_types']=dict(counts[j])
                base=col['notes'].split('Excel cached-value cell types:')[0].strip()
                col['notes']=(base+' Excel cached-value cell types: '+json.dumps(dict(counts[j]))+
                              '; profiling projection is VARCHAR.').strip()
                cols.append(dict(column=name,types=dict(counts[j])))
            evidence.append(dict(path=entry['path'],sheet=sheet.title,dataset=dataset,columns=cols))
            records=schema[dataset]['columns']
            with (OUT/f'02_schema_{dataset}.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=list(records[0]))
                writer.writeheader()
                for r in records:
                    writer.writerow({**r,'source_excel_types':json.dumps(r['source_excel_types'])})
        book.close()
    (OUT/'workbook_storage_types.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    (OUT/'schema.json').write_text(json.dumps(schema,indent=2,ensure_ascii=False),encoding='utf-8')
    print(f'Recorded native Excel cell types for {len(evidence)} worksheets.')


if __name__=='__main__':main()
