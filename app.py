"""Attentive payroll reconciliation. Four uploads in, one reconciliation per employee out, docx download.

The arithmetic is deterministic (services/audit.py). Groq reads payroll statements that have no text layer and maps
unfamiliar spreadsheet headers, and writes the one summary paragraph. It never produces a number or a cause.
"""
import os, io, json, uuid, time, traceback, threading
from flask import Flask, request, jsonify, send_file, render_template, abort, make_response

from services import build as builder
from services import report as reporter
from services import groq_client
from services import register_audit

app = Flask(__name__, static_folder='static', template_folder='templates')
app.config['MAX_CONTENT_LENGTH'] = 80 * 1024 * 1024
JOBS = {}
SAMPLE_DIR = os.environ.get('SAMPLE_DIR', '')
# SAMPLE_ALLOW: comma list of the sample names shown and runnable; empty shows all. Keeps client packs out of prospect demos.
SAMPLE_ALLOW = {x.strip() for x in os.environ.get('SAMPLE_ALLOW', '').split(',') if x.strip()}
DEMO_USER, DEMO_PASS = os.environ.get('DEMO_USER', ''), os.environ.get('DEMO_PASS', '')


@app.before_request
def _login():
    """Basic login, on only when DEMO_USER and DEMO_PASS are set on the service. /healthz stays open for the monitor."""
    if not (DEMO_USER and DEMO_PASS) or request.path == '/healthz':
        return None
    import hmac
    a = request.authorization
    if a and hmac.compare_digest(a.username or '', DEMO_USER) and hmac.compare_digest(a.password or '', DEMO_PASS):
        return None
    return make_response('Login required', 401, {'WWW-Authenticate': 'Basic realm="Payroll reconciliation"'})


def _file(field):
    f = request.files.get(field)
    if not f or not f.filename:
        return None
    return (f.read(), f.filename)


def _files(field):
    """Every file uploaded for one slot, as [(bytes, filename), ...].

    A client's census and proposal are often split: Aspermont ISD arrives as a master template
    plus four addition files, and taking only the first meant the run saw 13 of the 20 employees
    the mock deducted and reported the rest as missing.
    """
    out = []
    for f in request.files.getlist(field):
        if f and f.filename:
            out.append((f.read(), f.filename))
    return out


@app.get('/')
def index():
    ok, model = groq_client.health()
    page = render_template('index.html', groq_ok=ok, groq_model=model if ok else '', samples=_samples())
    # The page carries its own behaviour, so a browser holding an old copy shows old behaviour and looks like a
    # change that never happened. It is small; it is fetched fresh every time.
    resp = make_response(page)
    resp.headers['Cache-Control'] = 'no-store, max-age=0'
    return resp


def _samples():
    if not SAMPLE_DIR or not os.path.isdir(SAMPLE_DIR):
        return []
    out = []
    for name in sorted(os.listdir(SAMPLE_DIR)):
        d = os.path.join(SAMPLE_DIR, name)
        if os.path.isdir(d) and (not SAMPLE_ALLOW or name in SAMPLE_ALLOW):
            files = {k: None for k in ('census', 'report', 'before', 'after')}
            for f in os.listdir(d):
                l = f.lower()
                if 'census' in l or 'test' in l and l.endswith('.xlsx'):
                    files['census'] = files['census'] or f
                if 'test' in l and l.endswith('.xlsx'):
                    files['report'] = files['report'] or f
                if 'prev' in l or 'before' in l or 'previous' in l:
                    files['before'] = f
                if 'mock' in l or 'after' in l:
                    files['after'] = f
            out.append(dict(name=name, files=files))
    return out


@app.post('/audit')
def audit():
    """Start the run and return a job id at once. A full pack takes minutes, and a request held open that long comes
    back through the proxy as an HTML gateway page, which the page cannot parse. The browser polls /status instead."""
    client = (request.form.get('client') or '').strip()
    period = (request.form.get('period') or '').strip()
    sample = (request.form.get('sample') or '').strip()
    census_all, rep_all = [], []
    try:
        if sample:
            if SAMPLE_ALLOW and sample not in SAMPLE_ALLOW:
                return jsonify(error='Unknown sample.'), 400
            d = os.path.join(SAMPLE_DIR, sample)
            pick = lambda pred: next((os.path.join(d, f) for f in sorted(os.listdir(d)) if pred(f.lower())), None)
            census_p = pick(lambda l: l.endswith('.xlsx'))
            report_p = census_p
            before_p = pick(lambda l: ('prev' in l or 'previous' in l or 'before' in l) and l.endswith('.pdf'))
            after_p = pick(lambda l: ('mock' in l or 'after' in l) and l.endswith('.pdf'))
            rd = lambda p: (open(p, 'rb').read(), os.path.basename(p)) if p else None
            census, rep, before, after = rd(census_p), rd(report_p), rd(before_p), rd(after_p)
            client = client or sample
        else:
            census_all, rep_all = _files('census'), _files('proposal')
            census = census_all[0] if census_all else None
            rep = rep_all[0] if rep_all else None
            before, after = _file('payroll_before'), _file('payroll_after')
        if not (census or rep):
            return jsonify(error='Upload the census or the proposal report.'), 400
    except Exception as e:
        traceback.print_exc()
        return jsonify(error=f'{type(e).__name__}: {e}'), 400

    job = uuid.uuid4().hex[:12]
    JOBS[job] = dict(state='running', stage='reading the files', done=0, total=0, created=time.time())
    threading.Thread(target=_work, args=(job, census, rep, before, after, client, period),
                     kwargs=dict(census_more=census_all[1:], report_more=rep_all[1:]),
                     daemon=True).start()
    return jsonify(job=job, state='running')


def _work(job, census, rep, before, after, client, period, census_more=None, report_more=None):
    j = JOBS[job]
    t0 = time.time()
    try:
        def progress(done, total):
            stage = (f'reading payroll statements, {done} of {total}' if done
                     else f'reading {total} payroll statements')
            j.update(done=done, total=total, stage=stage)
        audits, summary, notes = builder.run(census_bytes=census[0] if census else None,
                                             report_bytes=rep[0] if rep else None,
                                             before=before, after=after, progress=progress,
                                             census_more=census_more, report_more=report_more)
        j.update(stage='writing the summary')
        files = [f"{label}: {blob[1]}" for label, blob in
                 (('Census', census), ('Proposal report', rep), ('Payroll before', before), ('Payroll after', after)) if blob]
        para = ''
        try:
            from services import prose
            para = prose.audit_paragraphs(summary, audits, client=client, period=period)
            notes.append(f'Opening paragraphs: {prose.LAST_REASON}')
            # No fallback prose. A paragraph that cannot be verified against the fact sheet does not go in
            # front of a client; the document carries the tables and the per-employee blocks either way.
        except Exception as e:
            notes.append(f'Summary paragraph unavailable: {str(e)[:120]}')
        for n in notes:                      # the run's own account of what it read belongs in the log
            print(f'[run {job}] {n}', flush=True)
        j.update(state='done', stage='done', audits=audits, summary=summary, notes=notes, client=client,
                 period=period, files=files, para=para,
                 # kept so the audit review can cut its exhibits from the register pages
                 payroll=dict(before=before[0] if before else None,
                              after=after[0] if after else None),
                 payload=dict(job=job, seconds=round(time.time() - t0, 1), client=client, period=period,
                              summary=summary, notes=notes, files=files, paragraph=para,
                              employees=[_row(a) for a in audits]))
    except Exception as e:
        traceback.print_exc()
        j.update(state='error', error=f'{type(e).__name__}: {e}')


@app.get('/status/<job>')
def status(job):
    j = JOBS.get(job)
    if not j:
        return jsonify(error='unknown job'), 404
    if j['state'] == 'done':
        return jsonify(state='done', **j['payload'])
    if j['state'] == 'error':
        return jsonify(state='error', error=j['error']), 500
    return jsonify(state='running', stage=j.get('stage', ''), done=j.get('done', 0), total=j.get('total', 0),
                   elapsed=round(time.time() - j['created'], 1))


def _row(a):
    d = a.as_dict()
    return dict(name=a.name, employee_id=a.employee_id, verdict=a.verdict, verdict_class=a.verdict_class,
                engine_allotment=a.engine.allotment, actual_net_change=a.actual_net_change,
                allotment_gap=a.allotment_gap, payroll_federal_savings=a.payroll_federal_savings,
                engine_federal_savings=a.engine.federal_savings, federal_gap=a.federal_gap,
                retirement_not_in_census=a.retirement_not_in_census,
                findings=[dict(label=f.label, amount=f.amount, detail=f.detail) for f in a.findings],
                before=d['before'], after=d['after'], engine=d['engine'], census=d['census'],
                pay_periods=a.pay_periods, expected_net_change=a.expected_net_change, identity_gap=a.identity_gap,
                primary_action=getattr(a, 'primary_action', ''),
                uncertainty=None if a.verdict_class == 'green' else getattr(a, 'uncertainty', None),
                page_keys=[k for k in (getattr(a.before, 'source', ''), getattr(a.after, 'source', '')) if k])


@app.get('/report/<job>.docx')
def download(job):
    j = JOBS.get(job)
    if not j:
        abort(404)
    if (request.args.get('format') or '').lower() == 'review':
        from services import review as reviewer
        data = reviewer.build(j['audits'], j['summary'], j['notes'], client=j['client'],
                              period=j['period'], files=j['files'], payroll=j.get('payroll'))
        name = f"{(j['client'] or 'payroll').replace(' ', '_')}_audit_review.docx"
        return send_file(io.BytesIO(data), as_attachment=True, download_name=name,
                         mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    data = reporter.build(j['audits'], j['summary'], j['notes'], client=j['client'], files=j['files'],
                          ai_paragraph=j['para'], period=j['period'])
    name = f"{(j['client'] or 'payroll').replace(' ', '_')}_reconciliation.docx"
    return send_file(io.BytesIO(data), as_attachment=True, download_name=name,
                     mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')


@app.post('/register')
def register_route():
    """Census + previous register + mock register -> the Proposal versus Payroll pack.

    For a Texas ESC payroll register (report 4packr01), which is a text PDF. The four-upload
    route above is for scanned payslips. Returns the docx, or JSON when ?format=json.
    """
    if not register_audit.AVAILABLE:
        return jsonify({'error': 'register analysis unavailable', 'detail': register_audit.IMPORT_ERROR}), 503
    cen, prev, mock = _file('census'), _file('previous'), _file('mock')
    missing = [n for n, v in (('census', cen), ('previous', prev), ('mock', mock)) if not v]
    if missing:
        return jsonify({'error': 'missing files', 'missing': missing}), 400
    try:
        fee_ee = float(request.form.get('fee_employee') or 0)
        fee_er = float(request.form.get('fee_employer') or 0)
    except ValueError:
        return jsonify({'error': 'fee_employee and fee_employer must be numbers'}), 400
    if fee_ee <= 0:
        return jsonify({'error': 'fee_employee is required'}), 400
    try:
        docx, xlsx, summary = register_audit.run(
            cen[0], cen[1], prev[0], mock[0],
            request.form.get('client', ''), fee_ee, fee_er,
            request.form.get('premium'), request.form.get('state'))
    except register_audit.RegisterError as e:
        # a parse that does not tie to the register's own totals page is a hard stop, never a
        # silent partial answer
        return jsonify({'error': 'parse gate failed', 'detail': str(e)}), 422
    except Exception as e:
        traceback.print_exc()
        return jsonify({'error': 'analysis failed', 'detail': str(e)}), 500
    if request.args.get('format') == 'json':
        return jsonify(summary)
    name = (summary.get('client') or 'Client').replace(' ', '_')
    if request.args.get('format') == 'xlsx':
        return send_file(io.BytesIO(xlsx), as_attachment=True,
                         download_name='%s_Proposal_vs_Payroll.xlsx' % name,
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    return send_file(io.BytesIO(docx), as_attachment=True,
                     download_name='%s_Proposal_vs_Payroll.docx' % name,
                     mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')


@app.route('/diag', methods=['GET', 'POST'])
def diag():
    from services import parse_files as P
    timing = None
    up = request.files.get('pdf')
    src = request.args.get('pdf')
    if up or src:
        import time
        data = up.read() if up else open(src, 'rb').read()
        idx = int(request.args.get('page', '0'))
        timing = {}
        t = time.time(); png = P.pdf_page_png(data, idx, scale=1.9); timing['render_full'] = round(time.time() - t, 2)
        timing['png_bytes'] = len(png)
        t = time.time(); ang = P._detect_rotation(data, idx); timing['detect_rotation'] = round(time.time() - t, 2)
        timing['angle'] = ang
        timing['osd'] = P._osd_rotation(data, idx)
        mid = P.pdf_page_png(data, idx, scale=1.4)
        timing['scores'] = {a: P._orientation_score(P._ocr_rotated(mid, a)) for a in (0, 180, 90, 270)}
        t = time.time(); txt = P._ocr_rotated(png, ang); timing['ocr_full_page'] = round(time.time() - t, 2)
        timing['chars'] = len((txt or '').strip())
    from services import pagestore as PS
    return jsonify(ocr=P.ocr_selftest(), timing=timing, store=PS.stats_summary(),
                   workers=os.environ.get('PDF_WORKERS', '6'),
                   jobs={k: dict(state=v.get('state'), stage=v.get('stage'), done=v.get('done'),
                                 total=v.get('total')) for k, v in JOBS.items()})


@app.post('/diag_pack')
def diag_pack():
    """Read a pack with the container's own OCR and report, page by page, which fields the label reader found.
    This is how coverage is measured on the engine that actually runs, rather than on a developer machine."""
    import time
    from services import parse_files as P
    up = request.files.get('pdf')
    if not up:
        return jsonify(error='post a pdf'), 400
    data = up.read()
    n = int(request.args.get('pages', '0')) or None
    rot, out = [None], []
    pages = P.pdf_pages_text(data) or []
    if not pages:
        import pypdfium2 as pdfium, io as _io
        pages = [''] * len(pdfium.PdfDocument(_io.BytesIO(data)))
    for i in range(len(pages) if n is None else min(n, len(pages))):
        t = time.time()
        try:
            text = P.ocr_page(data, i, hint_box=rot)
        except Exception as e:
            out.append(dict(page=i + 1, error=str(e)[:80])); continue
        r = P.parse_text_paycheck(text)
        keys = ('name', 'gross', 'federal', 'net_pay', 'taxable_wages', 'medicare_gross', 'social_security',
                'medicare', 'retirement', 'premium', 'fee', 'reimbursement')
        out.append(dict(page=i + 1, seconds=round(time.time() - t, 1), chars=len(text),
                        found={k: r.get(k) for k in keys},
                        missing=[k for k in ('name', 'federal', 'net_pay', 'taxable_wages', 'medicare_gross')
                                 if r.get(k) is None],
                        corrected=r.get('net_pay_corrected'), unreliable=r.get('net_pay_unreliable')))
    return jsonify(pages=out, needing_model=sum(1 for p in out if p.get('missing')))


@app.get('/store')
def store():
    """What the page store holds. A page read once is served from here on every later run."""
    from services import pagestore as PS
    return jsonify(**PS.stats_summary())


@app.post('/correct')
def correct():
    """Record a human correction to one figure on one page. The machine reading is kept; the correction is applied
    on top of it from the next run onwards, and the report says who changed it and why."""
    from services import pagestore as PS
    d = request.get_json(silent=True) or request.form
    key, fld = (d.get('page_key') or '').strip(), (d.get('field') or '').strip()
    if not key or not fld:
        return jsonify(error='page_key and field are required'), 400
    try:
        value = float(d.get('value'))
    except (TypeError, ValueError):
        return jsonify(error='value must be a number'), 400
    rec = PS.add_correction(key, fld, value, d.get('user') or 'unknown', d.get('reason') or '')
    if rec is None:
        return jsonify(error='no stored page with that key'), 404
    return jsonify(page_key=key, field=fld, effective=PS.effective_fields(rec).get(fld),
                   corrections=len(rec.get('corrections') or []))


@app.get('/page/<key>')
def page(key):
    """One stored page: what was read, from which words, and any corrections recorded against it."""
    from services import pagestore as PS
    rec = PS.load(key)
    if rec is None:
        return jsonify(error='unknown page'), 404
    reading = rec.get('reading') or {}
    return jsonify(page_key=key, source_file=rec.get('source_file'), page=rec.get('source_page_number'),
                   engine=rec.get('ocr_engine'), extractor_version=rec.get('extractor_version'),
                   identity_tokens=rec.get('identity_tokens'), fields=PS.effective_fields(rec),
                   gutters=reading.get('gutters'), n_words=len((reading.get('words') or [])),
                   corrections=rec.get('corrections'))


@app.get('/healthz')
def healthz():
    """Say which build is answering.

    Without this there is no way to tell a finished deploy from one still building, and the
    only check left is to upload a file and infer the version from the behaviour. Render sets
    RENDER_GIT_COMMIT; the OCR engine is reported too, because the scanned-register path
    depends on which one the platform actually has.
    """
    ok, model = groq_client.health()
    import importlib.util as _u
    ocr = ('macOS Vision' if _u.find_spec('ocrmac')
           else ('RapidOCR' if _u.find_spec('rapidocr_onnxruntime') else 'none'))
    return jsonify(status='ok', groq=ok, model=model, jobs=len(JOBS),
                   commit=(os.environ.get('RENDER_GIT_COMMIT') or 'local')[:7],
                   ocr=ocr)


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=bool(os.environ.get('DEBUG')))
