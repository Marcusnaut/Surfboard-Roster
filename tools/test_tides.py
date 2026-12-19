#!/usr/bin/env python3
"""Headless checks for tide handling (NOAA predictions, MLLW) in the app.

Serves the repo folder locally, mocks NOAA CO-OPS, Open-Meteo and the data branch, and checks the spot page,
the map's shore hazard data, session tide lookups and the move of saved rating tide ranges.
Usage: python3 tools/test_tides.py [REPO_DIR] [SHOTS_DIR]   (needs: pip install playwright; playwright install chromium)
"""
import json, math, os, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs
from playwright.sync_api import sync_playwright

REPO = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..'))
SHOTS = sys.argv[2] if len(sys.argv) > 2 else '/tmp/tide-shots'
os.makedirs(SHOTS, exist_ok=True)
PORT = 8791
B = f'http://127.0.0.1:{PORT}/'
results = []
def check(name, ok, info=None):
    results.append((name, bool(ok)))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  -> {info!r}'[:600]))

# Mock NOAA: semidiurnal-ish hi/lo every ~6.2 h, highs 1.65 m / lows 0.15 m above MLLW (Ventura-like).
H0 = datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
def noaa_hilo(begin, hours):
    out, t, k = [], H0, 0
    end = begin + timedelta(hours=hours)
    while t < end:
        if t >= begin:
            hi = k % 2 == 0
            out.append({'t': t.strftime('%Y-%m-%d %H:%M'), 'v': f"{(1.65 if (k // 2) % 2 == 0 else 0.95) if hi else (0.15 if (k // 2) % 2 == 0 else 0.55):.3f}", 'type': 'H' if hi else 'L'})
        t += timedelta(minutes=372); k += 1
    return out
noaa_hits = []
def noaa(route):
    u = route.request.url; noaa_hits.append(u)
    q = parse_qs(urlparse(u).query)
    assert q.get('datum') == ['MLLW'] and q.get('interval') == ['hilo'], u
    b = datetime.strptime(q['begin_date'][0], '%Y%m%d').replace(tzinfo=timezone.utc)
    route.fulfill(status=200, content_type='application/json', headers={'Access-Control-Allow-Origin': '*'}, body=json.dumps({'predictions': noaa_hilo(b, int(q['range'][0]))}))

def om_obj(q, lat):
    tz = q.get('timezone', ['GMT'])[0]
    if 'start_date' in q:
        t0 = datetime.strptime(q['start_date'][0], '%Y-%m-%d'); n = 24
    else:
        t0 = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0, tzinfo=None) - timedelta(hours=24); n = 24 * 8
    times = [(t0 + timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in range(n)]
    vals = {}
    for v in q.get('hourly', [''])[0].split(','):
        if not v: continue
        if v == 'sea_level_height_msl': vals[v] = [round(0.4 * math.sin(i / 2.0), 2) for i in range(n)]
        elif 'direction' in v: vals[v] = [275] * n
        elif 'period' in v: vals[v] = [14.0] * n
        elif 'height' in v: vals[v] = [1.6] * n
        elif v == 'sea_surface_temperature': vals[v] = [16.0] * n
        elif 'wind_speed' in v or 'gusts' in v: vals[v] = [3.0] * n
        elif v == 'temperature_2m': vals[v] = [17.0] * n
        else: vals[v] = [0] * n
    return {'latitude': float(lat), 'longitude': 0, 'utc_offset_seconds': 0, 'timezone': tz, 'hourly': {'time': times, **vals}}
def openmeteo(route):
    q = parse_qs(urlparse(route.request.url).query)
    lats = q.get('latitude', ['0'])[0].split(',')
    body = [om_obj(q, la) for la in lats] if len(lats) > 1 else om_obj(q, lats[0])
    route.fulfill(status=200, content_type='application/json', headers={'Access-Control-Allow-Origin': '*'}, body=json.dumps(body))

srv = subprocess.Popen([sys.executable, '-m', 'http.server', str(PORT), '--bind', '127.0.0.1', '-d', REPO], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1)
try:
    with sync_playwright() as p:
        br = p.chromium.launch()
        ctx = br.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=2, service_workers='block')
        def other(route):
            u = route.request.url
            if u.startswith(B): return route.continue_()
            if 'api.tidesandcurrents.noaa.gov' in u: return noaa(route)
            if 'open-meteo.com' in u: return openmeteo(route)
            if route.request.resource_type == 'image': return route.fulfill(status=200, content_type='image/png', body=open(os.path.join(REPO, 'icon-192.png'), 'rb').read())
            return route.fulfill(status=404, body='')
        ctx.route('**/*', other)
        pg = ctx.new_page()
        errs = []
        pg.on('pageerror', lambda e: errs.append(str(e)))
        pg.goto(B + 'index.html#/spots'); pg.wait_for_function("typeof S !== 'undefined' && S.spots && S.spots.length > 100", timeout=20000)

        # pure functions
        cur = pg.evaluate("""(() => { const H = 3600000, a = Date.UTC(2026, 11, 19, 1), b = a + 6 * H;
          const c = tideCurve([{ t: a, h: 1.6, type: 'high' }, { t: b, h: 0.2, type: 'low' }, { t: b + 6 * H, h: 1.4, type: 'high' }], a, b + 6 * H);
          const mid = c.find(p => p.t === a + 3 * H); return { n: c.length, turns: c.filter(p => p.turn).map(p => p.turn), mid: mid && mid.h, first: c[0].h, ttt: tideTurns(c).map(x => x.type + x.h) }; })()""")
        check('tide curve: half-cosine between NOAA turns, turns kept exact', abs(cur['mid'] - 0.9) < 1e-9 and cur['turns'] == ['high', 'low', 'high'] and cur['ttt'] == ['high1.6', 'low0.2', 'high1.4'], cur)
        st = pg.evaluate("tideStationFor(34.2753, -119.3042)")
        check('nearest NOAA station to C Street is Ventura', st and st['id'] == '9411189' and st['km'] < 5, st)
        check('no NOAA station far offshore', pg.evaluate("tideStationFor(30, -140)") is None)

        # spot page: NOAA tides, tide-table numbers
        pg.goto(B + 'index.html#/spot/spot%3Ac-street-surfers-point'); pg.wait_for_selector('#spotFc .fc', timeout=20000); pg.wait_for_timeout(800)
        txt = pg.inner_text('#spotFc')
        check('forecast footnote names NOAA Ventura and MLLW', 'NOAA predictions for Ventura' in txt and 'mean lower low water' in txt, txt[-400:])
        ex = pg.evaluate("(async () => { const ex = await forecastExtras(34.2753, -119.3042); return { datum: ex.tideDatum, src: ex.tideSrc && ex.tideSrc.id, msl: ex.tideMsl, max: Math.max(...ex.tide.map(p => p.h)), turns: ex.tide.filter(p => p.turn).length }; })()")
        check('spot forecast tide from NOAA in MLLW (highs 1.65 m), mean sea level worked out', ex['datum'] == 'MLLW' and ex['src'] == '9411189' and abs(ex['max'] - 1.65) < 1e-6 and 0.6 < ex['msl'] < 1.1 and ex['turns'] > 10, ex)
        ft = pg.evaluate("prefs.units") != 'm'
        check('days table shows tide-table heights (5.4 ft highs)', ('5.4 ft' in txt) if ft else ('1.65 m' in txt), txt[:600])
        q = parse_qs(urlparse(noaa_hits[-1]).query)
        check('NOAA asked for Ventura high/low predictions in meters above MLLW', q['station'] == ['9411189'] and q['units'] == ['metric'] and q['application'] == ['SurfboardTracker'], q)
        pg.screenshot(path=f'{SHOTS}/tide-spot.png', full_page=True)

        # shore hazard uses NOAA tide converted to mean sea level
        hz = pg.evaluate("""(async () => { const sp = spotById('spot:c-street-surfers-point'); rateCache.delete(sp.id); await loadRatingSeries([sp]); const c = rateCache.get(sp.id);
          const t = c.nt.tide.find(p => p.turn === 'high' && p.t > Date.now()).t, z = hazardAt(sp, t), raw = shoreHazard(1.6, 14, tideAt(c.nt.tide, t).h - c.nt.msl);
          return { has: !!c.nt, twl: z && z.twl, exp: raw && raw.twl, cond: seriesCond(sp, t).tide }; })()""")
        check('map hazard and ratings use NOAA tide (hazard from mean sea level, ratings in MLLW)', hz['has'] and abs(hz['twl'] - hz['exp']) < 1e-9 and abs(hz['cond'] - 1.65) < 1e-6, hz)

        # session tide lookup (past date)
        stt = pg.evaluate("sessionTide(spotById('spot:c-street-surfers-point'), '2026-12-10T08:00')")
        check('session tide from NOAA: MLLW height, stage, trend and the day\'s turns', stt and stt['datum'] == 'MLLW' and stt['station'] and 0 <= stt['h'] <= 1.66 and stt['stage'] in ('low', 'mid', 'high') and len(stt['turns']) >= 3 and stt['turns'][0]['t'].startswith('2026-12-10T'), stt)
        sw = pg.evaluate("fetchSwell(spotById('spot:c-street-surfers-point'), '2026-12-10T08:00', 60).then(x => x.tide)")
        check('logging a session saves the NOAA tide', sw and sw.get('datum') == 'MLLW', sw)

        # far from any station: model fallback, labeled
        fb = pg.evaluate("(async () => { const ex = await forecastExtras(30, -140); return { datum: ex.tideDatum, msl: ex.tideMsl, n: ex.tide.length }; })()")
        check('no station: model sea level fallback, labeled as such', fb['datum'] == 'model' and fb['msl'] == 0 and fb['n'] > 0, fb)

        # rating tide ranges saved before this build move to MLLW (+0.47 m)
        mg = pg.evaluate("""(async () => { const sp = spotById('spot:rincon');
          await putMany('spots', [{ ...sp, ratings: [{ id: 'rt', name: 'T', sources: [{ src: 'spot', windows: [], size: [2, 6], period: 12, w: 1 }], tide: { lo: -0.3, hi: 0.3 }, w: { h: 3, p: 2, wind: 1, tide: 1 } }] }]);
          await loadAll(); await migrateRatings(); await migrateRatings(); return spotById('spot:rincon').ratings[0].tide; })()""")
        check('old rating tide ranges moved up 0.47 m to MLLW, once', mg == {'lo': 0.17, 'hi': 0.77, 'datum': 'MLLW'}, mg)

        # pages load without script errors
        for h in ['#/map?c=34.3000,-119.3500&z=11&b=relief&l=hazard', '#/sessions/new', '#/settings/help']:
            pg.goto(B + 'index.html' + h); pg.wait_for_timeout(2500)
        check('help credits NOAA tide predictions', 'NOAA tide predictions' in pg.text_content('#main'))
        check('no script errors', not errs, errs[:5])
        br.close()
finally:
    srv.kill()
bad = [n for n, ok in results if not ok]
print('ALL PASS' if not bad else f'{len(bad)} FAILED', len(results))
sys.exit(1 if bad else 0)
