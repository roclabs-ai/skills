import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1]/'scripts/check.py'
BASE = dict(id='SECRET_A', txRef='SECRET_REF', amount=120, decimalDigits=2, button=1,
            sequence=3, status='pending_board_ack', ts='2026-12-15T12:00:01.222Z')
ACK = dict(BASE, status='board_ack', reason='board_ack')


def receipt(method='POS', paid=120, ref='SECRET_REF', req='SECRET_JOB', water=100):
    tx = dict(payment=dict(source=method, ref=ref), totals=dict(paid=paid),
              currency='MDL', decimalDigits=2)
    return dict(requestId=req, event='receiptArchived', job=dict(tx=tx), paymentRef=ref,
                boardRecord=dict(recordType={'POS':3, 'CARD':2, 'COIN':1, 'BILL':1}[method],
                                 paidAmount=paid, waterValue=water, sequence=99, cardNo=987654321))


class Check(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, *items):
        path = self.root/name
        path.write_text(''.join(json.dumps(item)+'\n' for item in items))
        return path

    def db(self, *rows):
        path = self.root/'orders.sqlite3'
        db = sqlite3.connect(path)
        db.execute('CREATE TABLE orders(order_no TEXT PRIMARY KEY, method, payment_reference, currency, '
                   'amount, paid_amount, decimal_places, state, created_at, paid_at, ended_at)')
        for key, method, ref, paid, state in rows:
            db.execute('INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (key,method,ref,'AWG',120,paid,2,state,'2026-12-15T12:00:00-04:00','',''))
        db.commit()
        db.close()
        return path

    def cli(self, *args, code=0):
        p = subprocess.run([sys.executable, SCRIPT, *args], text=True, capture_output=True)
        self.assertEqual(p.returncode, code, p.stderr)
        for secret in ('SECRET','987654321'):
            self.assertNotIn(secret,p.stdout+p.stderr)
        if code != 2:
            return json.loads(p.stdout)

    def test_pos(self):
        result = self.cli('lft','--ledger',self.write('ledger', BASE, ACK),
                          '--audit',self.write('audit',receipt(),
                          dict(requestId='SECRET_JOB', event='providerResult', printed=True)))
        self.assertEqual(result['groups'],1)
        self.assertFalse(result['flags'])
        row = result['records'][0]
        self.assertEqual(row['ledger_status'],'board_ack')
        self.assertEqual(row['receipt']['board'],'POS')
        self.assertEqual(row['receipt']['evidence'][-1]['source'],'audit:2')

    def test_pending_and_operator(self):
        manual = dict(BASE,id='SECRET_B', status='operator_required',reason='board_rejected',txRef='OTHER')
        result = self.cli('lft','--ledger',self.write('ledger', BASE, manual))
        self.assertEqual(result['groups'],2)
        self.assertEqual(result['flags']['no_ack_result'],1)
        self.assertEqual(result['flags']['operator_required'],1)

    def test_reused_reference(self):
        r = self.cli('lft','--ledger',self.write('ledger',BASE,ACK,ACK,dict(BASE,id='SECRET_B')),
                     '--audit',self.write('audit',receipt()))
        self.assertEqual(r['groups'],3)
        self.assertEqual(r['flags']['ambiguous_reference'],3)
        self.assertIn('repeat_or_conflicting_ledger',r['flags'])

    def test_mismatch_and_reprint(self):
        r = self.cli('lft','--ledger',self.write('ledger',BASE,ACK),
                     '--audit',self.write('audit',receipt(paid=99,water=0),
                     dict(requestId='SECRET_JOB',event='localPrintFailed'),
                     dict(requestId='SECRET_JOB',event='localReprintOk')))
        self.assertEqual(r['groups'],1)
        for f in ['check_print','board_amount_mismatch','zero_or_missing_water']:
            self.assertIn(f,r['flags'])

    def test_cash_card(self):
        r = self.cli('lft','--audit',self.write('audit',receipt('CARD',ref=''),
                     receipt('COIN',paid=0,ref='',req='SECRET_2')))
        self.assertEqual([i['board'] for i in r['records']],['CARD','CASH'])
        self.assertIn('zero_or_missing_paid',r['flags'])

    def test_cash_events(self):
        db = self.db(('SECRET1','coin','',150,2),('SECRET2','cash','',50,9))
        before = db.read_bytes()
        r = self.cli('xsl','--orders',db,'--events',self.write('events',
                     dict(type='coin_inserted',order_id='SECRET1',accumulated=150),
                     dict(type='bill_stack_unconfirmed',order_id='SECRET2'),
                     dict(type='bill_inserted',order_id='SECRET2',accumulated=40)))
        self.assertEqual(db.read_bytes(),before)
        for f in ['overpaid','CashPaymentInterrupted','check_cash_total','bill_stack_unconfirmed']:
            self.assertIn(f,r['flags'])

    def test_qr_namespace(self):
        db = self.db(('SECRET1','qr','SECRET2',120,2),('SECRET2','cash','',120,2))
        r = self.cli('xsl','--orders',db,'--events',self.write('events',
                     dict(type='qr_paid_after_cancel',order_id='SECRET2'),
                     dict(type='wash_started',order_id='SECRET2')))
        self.assertEqual(r['groups'],2)
        self.assertIn('qr_paid_after_cancel',r['records'][0]['flags'])
        self.assertEqual(r['records'][1]['evidence'][-1]['event'],'wash_started')

    def test_qr_ambiguous(self):
        db = self.db(('SECRET1','qr','SECRET3',120,2),('SECRET2','qr','SECRET3',120,2))
        r = self.cli('xsl','--orders',db,'--events',self.write('events',
                     dict(type='qr_amount_mismatch',order_id='SECRET3')))
        self.assertEqual(r['groups'],3)
        self.assertEqual(r['flags']['ambiguous_qr_reference'],3)

    def test_states(self):
        db = self.db(*[(str(i),'pos','',100 if i==13 else 120,i) for i in range(15)])
        r = self.cli('xsl','--orders',db,'--events',self.write('events',
                     dict(type='wash_recovered',order_id='2',state=2)))
        self.assertEqual(r['flags']['E601'],3)
        for f in ['StartFailed','PaymentUnconfirmed','amount_mismatch','WashEndUnconfirmed','wash_recovered']:
            self.assertIn(f,r['flags'])

    def test_aruba_unlinked(self):
        events = self.write('events',dict(type='bill_inserted',amount=10),
                            dict(type='wash_started'),dict(type='wash_finished'))
        r = self.cli('xsl','--events',events)
        self.assertEqual(r['groups'],3)
        self.assertEqual(r['flags']['unlinked'],3)

    def test_invalid_lines(self):
        p = self.write('ledger',BASE)
        with p.open('a') as f:
            f.write('{"id":"SECRET","id":"SECRET"}\n{"id":')
        out = self.root/'report.json'
        r = self.cli('lft','--ledger',p,'--limit','0','--output',out,code=1)
        self.assertEqual(r['skipped_lines'],['ledger:2','ledger:3'])
        self.assertFalse(r['records'])
        self.assertNotIn('SECRET',out.read_text())
        self.cli('lft','--ledger',p,'--output',out,code=2)

    def test_incomplete_db(self):
        db = self.db(('SECRET1','pos','',120,1))
        Path(str(db)+'-wal').touch()
        self.cli('xsl','--orders',db,code=2)
        self.cli('xsl',code=2)

    def test_late_print_and_conflict(self):
        audit = self.write('audit',receipt(),dict(requestId='SECRET_JOB',event='providerResultAfterArchive',
                           result=dict(printed=True,status='ok',errorMessage='SECRET')),
                           dict(event='providerTestResult',requestId='TEST'))
        r = self.cli('lft','--audit',audit,'--ledger',self.write('ledger',BASE,dict(ACK,amount=999)))
        self.assertEqual(r['groups'],2)
        self.assertIn('ledger_conflict',r['flags'])
        self.assertIn('late_result',r['flags'])
        self.assertTrue(r['records'][1]['evidence'][-1]['printed'])

    def test_request_conflict(self):
        bad = receipt()
        bad['job']['requestId'] = 'SECRET_OTHER'
        r = self.cli('lft','--audit',self.write('audit',bad),'--ledger',self.write('ledger',BASE,ACK))
        self.assertEqual(r['groups'],2)
        self.assertIn('request_conflict',r['flags'])

    def test_cash_label(self):
        r = self.cli('lft','--audit',self.write('audit',receipt('BILL',ref='')))
        self.assertEqual(r['records'][0]['board'],'CASH')
        self.assertNotIn('method_conflict',r['flags'])

    def test_qr_fraction(self):
        r = self.cli('xsl','--events',self.write('events',
                     dict(type='qr_amount_mismatch',order_id='SECRET',expected_amount=1.25,server_amount=1.5)))
        ev = r['records'][0]['evidence'][0]
        self.assertEqual((ev['expected_amount'],ev['server_amount']),(1.25,1.5))

    def test_no_board_evidence(self):
        job = receipt()
        del job['boardRecord']
        r = self.cli('lft','--ledger',self.write('ledger',BASE,ACK),
                     '--audit',self.write('audit',job))
        self.assertEqual(r['records'][0]['ledger_status'],'board_ack')
        self.assertIn('no_board_record',r['flags'])
