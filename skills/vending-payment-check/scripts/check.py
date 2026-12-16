"""Offline, per-order evidence review. Never contact a terminal or payment service."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

LIMIT = 32 * 1024 * 1024
STATES = ('Paid Washing Completed Stopped StartFailed PaymentPending PaymentUnconfirmed '
          'PaymentFailed PaymentCancelled CashPaymentInterrupted PaidStartNotSent '
          'PaidStartRejected PaidStartUnconfirmed PaymentAmountMismatch WashEndUnconfirmed').split()


def require(condition):
    if not condition:
        raise ValueError


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj)
        obj[key] = value
    return obj


def number(n):
    return n if type(n) is int and 0 <= n <= 2**63-1 else None


def token(value):
    return value if isinstance(value, str) and value.strip() and len(value) <= 256 else None


def pick(value, choices):
    return value if value in choices.split() else 'unknown'


def state(n):
    return STATES[n] if number(n) is not None and n < len(STATES) else 'unknown'


def item(kind):
    return dict(kind=kind, evidence=[], flags=[])


def flag(row, value):
    if value not in row['flags']:
        row['flags'].append(value)


def evidence(row, source, event, obj, *fields):
    entry = dict(source=source, event=event)
    if isinstance(obj.get('ts'), str):
        try:
            entry['time'] = datetime.fromisoformat(obj['ts'].replace('Z', '+00:00')).isoformat()
        except ValueError:
            flag(row, 'invalid_time')
    for name in fields:
        if number(obj.get(name)) is not None:
            entry[name] = obj[name]
    row['evidence'].append(entry)
    return entry


def valid(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= LIMIT)


def lines(path, prefix, warnings):
    if not path:
        return
    valid(path)
    with path.open('rb') as stream:
        for i, raw in enumerate(stream, 1):
            require(i <= 50000)
            if not raw.strip():
                continue
            source = f'{prefix}:{i}'
            try:
                require(len(raw) <= 131072)
                obj = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique)
                require(isinstance(obj, dict))
            except (ValueError, RecursionError):
                warnings.append(source)
                continue
            yield source, obj


def orders(path):
    if not path:
        return
    valid(path)
    for suffix in ('-wal', '-journal'):
        require(not Path(str(path) + suffix).exists())
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        require(db.execute("SELECT type FROM sqlite_master WHERE name='orders'").fetchone() == ('table',))
        db.row_factory = sqlite3.Row
        sql = """SELECT order_no,method,payment_reference,currency,amount,paid_amount,
                        decimal_places,state,created_at,paid_at,ended_at FROM orders
                 ORDER BY created_at,order_no LIMIT 50001"""
        for n, row in enumerate(db.execute(sql), 1):
            require(n <= 50000)
            yield n, dict(row)


def xsl(args, warnings):
    rows, refs = {}, defaultdict(set)
    for n, obj in orders(args.orders):
        key = token(obj['order_no'])
        require(key and ('local', key) not in rows)
        row = rows['local', key] = item('order')
        method = pick(obj['method'], 'coin cash qr pos free')
        status = state(obj['state'])
        row.update(method=method, state=status, currency=pick(obj['currency'], 'AWG USD ƒ $'),
                   decimal_places=number(obj['decimal_places']))
        if method == 'qr' and token(obj['payment_reference']):
            refs[obj['payment_reference']].add(key)
        entry = evidence(row, f'orders:{n}', status, obj, 'amount', 'paid_amount')
        for name in ('created_at', 'paid_at', 'ended_at'):
            if obj.get(name):
                try:
                    entry[name] = datetime.fromisoformat(str(obj[name]).replace('Z', '+00:00')).isoformat()
                except ValueError:
                    flag(row, 'invalid_time')
        if status in STATES[:4] + STATES[10:] and 'paid_at' not in entry and method != 'free':
            flag(row, 'missing_paid_time')
        due, paid = number(obj['amount']), number(obj['paid_amount'])
        if None in (due, paid) or row['decimal_places'] not in (0, 2) or status == 'unknown':
            flag(row, 'check_fields')
        elif paid > due and method in ('cash', 'coin'):
            flag(row, 'overpaid')
        elif paid != due and (paid > due or status in STATES[:4] + STATES[10:]):
            flag(row, 'amount_mismatch')
        if status in STATES[10:13]:
            flag(row, 'E601')
        if status not in ('Washing', 'Completed'):
            flag(row, status)
    for ids in refs.values():
        if len(ids) > 1:
            for key in ids:
                flag(rows['local', key], 'ambiguous_qr_reference')

    supported = ('coin_inserted bill_inserted coin_overpayment bill_stack_unconfirmed bill_pulses_dropped '
                 'cash_acceptor_fault_latched qr_paid qr_paid_after_cancel qr_amount_mismatch '
                 'pos_payment_finished payment_precheck_failed payment_failed order_cancelled '
                 'device_start_failed wash_started wash_finished wash_recovered wash_paused '
                 'order_cleared_by_device_stop coin_acceptor_disable_failed bill_acceptor_disable_failed')
    for src, obj in lines(args.events, 'events', warnings):
        event = pick(obj.get('type'), supported)
        if event == 'unknown':
            continue
        key = token(obj.get('order_id'))
        qr = event.startswith('qr_') or event == 'order_cleared_by_device_stop' or (
            event == 'order_cancelled' and obj.get('method') == 'qr')
        if not key:
            group = ('unlinked', src)
        elif qr:
            ids = refs.get(key, set())
            group = ('local', next(iter(ids))) if len(ids) == 1 else ('qr', key)
        else:
            group = ('local', key)
        row = rows.setdefault(group, item('events_only'))
        if not key:
            flag(row, 'unlinked')
        elif qr and len(refs.get(key, set())) > 1:
            flag(row, 'ambiguous_qr_reference')
        entry = evidence(row, src, event, obj, 'amount', 'accumulated', 'paid_amount', 'cash_received',
                         'denomination', 'overpaid_amount', 'duration_sec', 'forfeited_amount')
        if event == 'qr_amount_mismatch':
            for name in ('expected_amount', 'server_amount'):
                value = obj.get(name)
                if type(value) in (int, float) and 0 <= value <= 2**31-1:
                    entry[name] = value
                else:
                    flag(row, 'check_fields')
        if 'currency' in obj:
            entry['currency'] = pick(obj['currency'], 'AWG USD ƒ $')
        if event in ('coin_inserted', 'bill_inserted') and row.get('method'):
            if row['method'] != ('coin' if event == 'coin_inserted' else 'cash'):
                flag(row, 'method_conflict')
            if entry.get('currency') and entry['currency'] != row['currency']:
                flag(row, 'check_currency')
        if 'state' in obj or 'order_state' in obj:
            entry['state'] = state(obj.get('order_state', obj.get('state')))
            if entry['state'] in STATES[10:13]:
                flag(row, 'E601')
        if event not in ('coin_inserted', 'bill_inserted', 'wash_started', 'wash_finished', 'qr_paid'):
            flag(row, event)
        if event == 'wash_started' and row.get('state') in STATES[4:14]:
            flag(row, 'check_start_state')
    for row in rows.values():
        if row['kind'] == 'order' and row['method'] in ('cash', 'coin'):
            amounts = [e.get('accumulated') for e in row['evidence']
                       if e['event'] in ('coin_inserted', 'bill_inserted') and 'accumulated' in e]
            if amounts and amounts[-1] != row['evidence'][0].get('paid_amount'):
                flag(row, 'check_cash_total')
    return list(rows.values())


def lft(args, warnings):
    ledger, jobs = {}, {}
    refs, requests = defaultdict(set), defaultdict(set)
    for src, obj in lines(args.ledger, 'ledger', warnings):
        key = token(obj.get('id'))
        status = pick(obj.get('status'), 'pending_board_ack board_ack operator_required')
        if not key or status == 'unknown':
            warnings.append(src)
            continue
        row = ledger.setdefault(key, item('pos_ledger'))
        ref = token(obj.get('txRef'))
        if ref:
            refs[ref].add(key)
        entry = evidence(row, src, status, obj, 'amount', 'decimalDigits', 'button', 'sequence')
        reason = pick(obj.get('reason'), 'board_rejected board_ack_timeout board_ack')
        if reason != 'unknown':
            entry['reason'] = reason
        if status == 'board_ack' and 'ledger_status' not in row:
            flag(row, 'missing_pending')
        if status == 'operator_required':
            flag(row, status)
        if 'amount' not in entry or 'decimalDigits' not in entry:
            flag(row, 'check_fields')
        fingerprint = (ref, entry.get('amount'), entry.get('decimalDigits'), entry.get('button'), entry.get('sequence'))
        if row.setdefault('_key', fingerprint) != fingerprint:
            flag(row, 'ledger_conflict')
        if 'ledger_status' in row and (row['ledger_status'] != 'pending_board_ack' or status == 'pending_board_ack'):
            flag(row, 'repeat_or_conflicting_ledger')
        row['ledger_status'] = status
    events = ('printSkipped waitingForProvider providerReceiptCreated submit localPrintNotQueued '
              'localReprintQueued localPrintQueued localProbeFailed localReprintOk localPrintOk '
              'localReprintFailed localPrintFailed providerUnavailableDuringReplay providerResult '
              'receiptArchived localAutoRetryExhausted localAutoRetryCancelledForReprint '
              'providerResultAfterArchive archivedLocalPrintOk archivedLocalPrintFailed archivedProbeResult')
    for src, obj in lines(args.audit, 'audit', warnings):
        if obj.get('event') in ('providerTestResult', 'printingSettingChanged'):
            continue
        key = token(obj.get('requestId'))
        event = pick(obj.get('event'), events)
        if not key or event == 'unknown':
            warnings.append(src)
            continue
        row = jobs.setdefault(key, item('receipt'))
        entry = evidence(row, src, event, obj)
        result = obj.get('result', {})
        printed = obj.get('printed', result.get('printed'))
        if type(printed) is bool:
            entry['printed'] = printed
        if 'outcome' in obj:
            entry['outcome'] = pick(obj['outcome'], 'printed not_confirmed_printed')
        if 'status' in obj or 'status' in result:
            entry['status'] = pick(obj.get('status', result.get('status')),
                                   'ok nonfiscal failed unavailable unknown')
            if entry['status'] not in ('ok', 'nonfiscal'):
                flag(row, 'check_print')
        if event == 'providerResultAfterArchive' or event.startswith('archived'):
            flag(row, 'late_result')
        if event in ('localPrintFailed', 'localReprintFailed', 'localAutoRetryExhausted',
                     'localPrintNotQueued', 'localProbeFailed', 'archivedLocalPrintFailed') or entry.get('printed') is False:
            flag(row, 'check_print')
        if event == 'printSkipped':
            flag(row, 'printing_skipped')
        job = obj.get('job', {})
        if job.get('requestId', key) != key:
            flag(row, 'request_conflict')
        if token(obj.get('orderNo')) and row.setdefault('_order', obj['orderNo']) != obj['orderNo']:
            flag(row, 'request_conflict')
        tx = job.get('tx', {})
        payment = tx.get('payment', {})
        for ref in [token(obj.get('paymentRef')), token(payment.get('ref'))]:
            if ref:
                requests[ref].add(key)
                row.setdefault('_refs', set()).add(ref)
        order_no = token(tx.get('order', {}).get('no'))
        if order_no and row.setdefault('_order', order_no) != order_no:
            flag(row, 'request_conflict')
        if tx:
            method = pick(payment.get('source'), 'COIN BILL CARD POS')
            facts = dict(method=method, currency=pick(tx.get('currency'), 'MDL USD EUR AWG'),
                         paid=number(tx.get('totals', {}).get('paid')), decimalDigits=number(tx.get('decimalDigits')))
            if any(k in row and row[k] != val for k, val in facts.items()):
                flag(row, 'request_conflict')
            else:
                row.update(facts)
        if 'boardRecord' in obj:
            board = obj['boardRecord']
            require(isinstance(board, dict))
            event_row = evidence(row, src, 'boardRecord', board, 'recordType', 'sequence',
                                 'paidAmount', 'cashInserted', 'waterValue')
            if 'board' in row:
                flag(row, 'multiple_board_records')
                if row['_board'] != board:
                    flag(row, 'request_conflict')
            row['_board'] = board
            row['board'] = {1:'CASH', 2:'CARD', 3:'POS'}.get(event_row.get('recordType'), 'unknown')
            if not event_row.get('paidAmount'):
                flag(row, 'zero_or_missing_paid')
            if not event_row.get('waterValue'):
                flag(row, 'zero_or_missing_water')
    for ref, ids in refs.items():
        if len(ids) > 1 or len(requests[ref]) > 1:
            for key in ids:
                flag(ledger[key], 'ambiguous_reference')
    separate = []
    for job in jobs.values():
        job.pop('_order', None)
        job.pop('_board', None)
        links = job.pop('_refs', set())
        ref = next(iter(links), None)
        ids = refs.get(ref, set())
        if 'board' not in job:
            flag(job, 'no_board_record')
        elif job['board'] == 'CASH' and job.get('method') in ('BILL', 'COIN'):
            pass
        elif job.get('method', job['board']) != job['board']:
            flag(job, 'method_conflict')
        for entry in job['evidence']:
            if entry['event'] == 'boardRecord' and job.get('paid') is not None and entry.get('paidAmount') != job['paid']:
                flag(job, 'amount_mismatch')
        if 'request_conflict' in job['flags']:
            separate.append(job)
            continue
        if len(links) == len(ids) == len(requests.get(ref, set())) == 1:
            row = ledger[next(iter(ids))]
            if ('ledger_conflict' not in row['flags']
                    and job.get('method', 'POS') == job.get('board', 'POS') == 'POS'):
                row['receipt'] = job
                _, amount, digits, _, _ = row['_key']
                if job.get('paid') is not None and (job['paid'], job.get('decimalDigits')) != (amount, digits):
                    flag(row, 'amount_or_scale_mismatch')
                if any(e['event'] == 'boardRecord' and e.get('paidAmount') != amount for e in job['evidence']):
                    flag(row, 'board_amount_mismatch')
                continue
        if links:
            flag(job, 'ambiguous_reference' if ids or len(links) > 1 else 'no_ledger_link')
        separate.append(job)
    for row in ledger.values():
        row.pop('_key')
        if row['ledger_status'] == 'pending_board_ack':
            flag(row, 'no_ack_result')
        if 'receipt' not in row:
            flag(row, 'no_linked_receipt')
    return list(ledger.values()) + separate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='project', required=True)
    for project, options in (('lft', ['ledger', 'audit']), ('xsl', ['orders', 'events'])):
        command = commands.add_parser(project)
        for name in options:
            command.add_argument('--' + name, type=Path)
        command.add_argument('--limit', type=int, default=30)
        command.add_argument('--output', type=Path)
    args = parser.parse_args()
    warnings = []
    try:
        require(args.limit >= 0)
        rows = (lft if args.project == 'lft' else xsl)(args, warnings)
        require(rows)
        counts = Counter()
        for n, row in enumerate(rows, 1):
            row['alias'] = f'R{n}'
            counts.update(row['flags'])
            counts.update(row.get('receipt', {}).get('flags', []))
        result = dict(project=args.project, groups=len(rows), flags=counts,
                      skipped_lines=warnings, records=rows)
        if args.output:
            with args.output.open('x', encoding='utf8') as f:
                json.dump(result, f, indent=2)
        result['records'] = rows[:args.limit]
        print(json.dumps(result, indent=2))
        return 1 if warnings else 0
    except (ValueError, TypeError, AttributeError, OSError, sqlite3.Error, OverflowError):
        parser.error('check source format, size, offline database copy and output path')


if __name__ == '__main__':
    raise SystemExit(main())
