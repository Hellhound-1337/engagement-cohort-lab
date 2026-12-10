"""Aggregate the exact approved UCI artifact offline; never export record IDs."""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import sqlite3
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile

SOURCE='https://archive.ics.uci.edu/dataset/352/online+retail'
DOI='https://doi.org/10.24432/C5BW33'
LICENSE='https://creativecommons.org/licenses/by/4.0/'
SH256='f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b'
SCHEMA='m02-uci-purchase-only-v1'
COHORTS=range(1,12)
HORIZONS=(1,2,3)
MINIMUM=10
NS='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
XLSX='Online Retail.xlsx'
SHEET='xl/worksheets/sheet1.xml'
START=date(1899,12,30)
LOW=date(2010,12,1)
UPPER=date(2011,12,10)
SIZE_LIMIT=26_000_000


def pin(path):
    with open(path,'rb') as fp:
        raw=fp.read(SIZE_LIMIT+1)
    if len(raw)>SIZE_LIMIT or sha256(raw).hexdigest()!=SH256:
        raise ValueError('Use the exact pinned UCI dataset archive. No arbitrary workbook is accepted.')
    return raw


def extract(raw):
    """Produce distinct in-memory purchaser-month observations plus audit counts."""
    by_buyer=defaultdict(set)
    counts=Counter()
    with ZipFile(BytesIO(raw)) as archive:
        if archive.namelist()!=[XLSX] or archive.getinfo(XLSX).file_size>SIZE_LIMIT:
            raise ValueError('Unrecognized UCI archive.')
        with ZipFile(BytesIO(archive.read(XLSX))) as workbook:
            if workbook.getinfo(SHEET).file_size>190_000_000:
                raise ValueError('UCI worksheet exceeds the pinned bound.')
            sheet_metadata=workbook.read('xl/workbook.xml')
            if b'date1904="1"' in sheet_metadata or b'date1904="true"' in sheet_metadata:
                raise ValueError('Unexpected workbook calendar.')
            with workbook.open(SHEET) as sheet:
                container=None
                for event, elem in iterparse(sheet,events=('start','end')):
                    if event=='start' and elem.tag==NS+'sheetData':
                        container=elem
                    if event!='end' or elem.tag!=NS+'row':
                        continue
                    line=int(elem.get('r'))
                    if line>541910:
                        raise ValueError('Unexpected extra worksheet rows.')
                    if line>1:
                        counts['rows']+=1
                        cells={cell.attrib['r'][0]:(cell.get('t','n'),cell.findtext(NS+'v'))
                               for cell in elem if cell.tag==NS+'c' and cell.attrib['r'][0] in 'ADEFG'}
                        keep(by_buyer,counts,cells)
                    container.remove(elem)
    if counts['rows']!=541909 or not by_buyer:
        raise ValueError('Unexpected worksheet row count or no eligible observations.')
    return by_buyer,counts


def keep(by_buyer, counts, cells):
    fields=[cells.get(k,('n',None)) for k in ('A','D','E','F','G')]
    (i,inv),(q,qty),(d,serial),(p,unit),(u,buyer)=fields
    # Non-numeric invoice codes (including cancellation/admin) and nonpositive
    # lines are not evidence of a purchase. A later return cannot be zeroed.
    if i!='n' or not inv or not inv.isdigit() or len(inv)!=6:
        counts['excluded_invoice_code']+=1
        return
    try:
        if not (q==d==p==u=='n') or not qty or not serial or not unit:
            raise ValueError
        day=START+timedelta(days=math.floor(float(serial)))
        if not LOW<=day<UPPER:
            raise ValueError
        if int(qty)<=0 or float(unit)<=0 or not math.isfinite(float(unit)):
            counts['excluded_nonpositive']+=1
            return
    except (ValueError,OverflowError):
        counts['excluded_malformed']+=1
        return
    if not buyer or not buyer.isdigit() or len(buyer)!=5:
        counts['excluded_customer_id']+=1
        return
    counts['eligible_purchase_lines_all_dates']+=1
    month=(day.year-2010)*12+day.month-12
    if month<=11:
        by_buyer[int(buyer)].add(month)


def count_rows(observed):
    first=defaultdict(list)
    for months in observed.values():
        first[min(months)].append(months)
    return {(base, h):(len(first[base]),sum(base+h in months for months in first[base]))
            for base in COHORTS for h in HORIZONS if base+h<=11}


def sql_oracle(observed):
    # Different aggregation algorithm: database GROUP BY + self-join.
    with sqlite3.connect(':memory:') as db:
        db.execute('create table m (buyer integer, month integer, primary key (buyer, month)) without rowid')
        db.executemany('insert into m values (?,?)',((buyer,month) for buyer, months in observed.items()
                                                    for month in months))
        orders=db.execute('''
            with first_seen as (select buyer,min(month) base from m group by buyer),
                 h(k) as (values(1),(2),(3))
            select base,k,count(*),count(ret.buyer)
              from first_seen cross join h
              left join m ret on ret.buyer=first_seen.buyer and ret.month=base+k
             where base>=1 and base+k<=11
             group by base,k
        ''').fetchall()
    computed={(base,h):(n,r) for base,h,n,r in orders}
    return {(base,h):computed.get((base,h),(0,0)) for base in COHORTS for h in HORIZONS if base+h<=11}


def build(path):
    observed,counts=extract(pin(path))
    value=count_rows(observed)
    if value!=sql_oracle(observed):
        raise ValueError('Independent SQLite baseline disagrees; do not publish the aggregate.')
    cells=[]
    for base in COHORTS:
        for horizon in HORIZONS:
            cell=dict(cohort=f'2011-{base:02}',horizon=horizon,
                      target=f'2011-{base+horizon:02}' if base+horizon<=12 else f'2012-{base+horizon-12:02}')
            if base+horizon>11:
                cell.update(state='incomplete',eligible=None,returned=None)
            else:
                n,r=value[base,horizon]
                if min(r,n-r)<MINIMUM:
                    cell.update(state='suppressed',eligible=None,returned=None)
                else:
                    cell.update(state='published',eligible=n,returned=r)
            cells.append(cell)
    return dict(schema=SCHEMA,source=dict(name='Chen (2015), Online Retail, UCI Machine Learning Repository',
                         catalog=SOURCE,doi=DOI,license=LICENSE,archive_sha256=SH256),
                eligibility=dict(source_rows=counts['rows'],excluded_invoice_code=counts['excluded_invoice_code'],
                                 excluded_nonpositive=counts['excluded_nonpositive'],
                                 excluded_malformed=counts['excluded_malformed'],
                                 excluded_customer_id=counts['excluded_customer_id'],
                                 positive_eligible_line_rows_all_dates=counts['eligible_purchase_lines_all_dates']),
                oracle='in-memory SQLite GROUP BY and self-join agree for all complete cells',
                cells=cells)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive',type=Path)
    p.add_argument('output',type=Path)
    args=p.parse_args()
    result=build(args.archive)
    with args.output.open('x',encoding='utf-8') as fp:
        json.dump(result,fp,indent=2,ensure_ascii=False,allow_nan=False)
        fp.write('\n')


if __name__=='__main__':
    main()
