# Browser end-to-end: an order queued offline by user A must never be submitted under user B's login,
# must still be delivered once A signs in again, and logout must wipe the cart / cached driver route.
# Needs: pip install playwright && playwright install chromium. Run: python3 e2e/queue_owner_test.py
import json, os, pathlib, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(os.environ.get('TW_SRC', pathlib.Path(__file__).resolve().parent.parent))
WORK = tempfile.mkdtemp(prefix='tw-qown-'); PORT = '3339'; BASE = f'http://localhost:{PORT}'
env = dict(os.environ, DATA_DIR=WORK + '/data', PORT=PORT, DEV_OTP='1', ADMIN_PHONE='967700000001')
srv = subprocess.Popen(['node', '--disable-warning=ExperimentalWarning', str(ROOT / 'server/src/index.js')], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(2)

def api(method, path, body=None, token=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={'content-type': 'application/json', **({'authorization': f'Bearer {token}'} if token else {})})
    with urllib.request.urlopen(req) as r: return json.loads(r.read())
def token(phone, name):
    code = api('POST', '/api/auth/request-otp', {'phone': phone})['dev_code']
    return api('POST', '/api/auth/verify', {'phone': phone, 'code': code, 'name': name})['token']

errors, ok = [], []
def check(name, cond):
    ok.append(bool(cond)); print(('PASS ' if cond else 'FAIL ') + name)

A, B = ('967711777001', 'عميل أول رباعي الاسم'), ('967711777002', 'عميل ثاني رباعي الاسم')
try:
    admin = token('967700000001', 'مدير النظام الاول الرئيسي')
    api('POST', '/api/admin/zones', {'name': 'صنعاء', 'fee': 1000}, admin)
    api('POST', '/api/admin/products', {'name': 'حذاء ميداني', 'price': 20000, 'stock': 5, 'cod_mode': 'full'}, admin)
    with sync_playwright() as p:
        b = p.chromium.launch(); ctx = b.new_context(viewport={'width': 420, 'height': 900}); pg = ctx.new_page()
        pg.on('pageerror', lambda e: errors.append(str(e)))

        def login(phone, name):
            pg.goto(BASE + '/')
            pg.fill('input[placeholder^="رقم الهاتف"]', phone); pg.fill('input[placeholder^="الاسم"]', name)
            pg.click('text=إرسال رمز واتساب'); pg.wait_for_selector('#banner:has-text("رمز التجربة")')
            pg.fill('input[placeholder="رمز التحقق"]', re.search(r'(\d{6})', pg.inner_text('#banner')).group(1)); pg.click('button:has-text("تأكيد")')
            pg.wait_for_selector('nav button:has-text("خروج")')
        queue = lambda: pg.evaluate("JSON.parse(localStorage.tw_queue || '[]')")
        def until(cond, timeout=15):   # poll from Python: wait_for_function evals a string, which the app's CSP forbids
            end = time.time() + timeout
            while time.time() < end:
                if cond(): return True
                pg.wait_for_timeout(200)
            return False
        orders_of = lambda tok: len(api('GET', '/api/orders', None, tok))

        login(*A); pg.wait_for_selector('.grid .card')
        pg.click('.grid .card button:has-text("أضف")'); pg.wait_for_selector('h3:has-text("السلة")')
        pg.fill('input[placeholder^="اسم عنوان"]', 'المنزل'); pg.click('button:has-text("حفظ العنوان")')
        pg.wait_for_selector('select option:text("المنزل")', state='attached'); pg.wait_for_selector('.mute:has-text("توصيل")')
        ctx.set_offline(True); pg.click('button:has-text("تأكيد الطلب")')
        check('offline order was queued', until(lambda: len(queue()) == 1))
        a_id = api('GET', '/api/me', None, token(*A))['id']
        check('queued entry is tagged with the creating account', queue()[0].get('uid') == a_id)
        pg.click('nav button:has-text("المتجر")'); pg.click('.grid .card button:has-text("أضف")')   # leave something in the cart
        pg.click('nav button:has-text("خروج")'); pg.wait_for_selector('input[placeholder^="رقم الهاتف"]')
        check('logout wiped the cart', pg.evaluate("localStorage.tw_cart === undefined || localStorage.tw_cart === '[]'"))
        check("logout kept A's unsent order (owner-tagged)", len(queue()) == 1)

        ctx.set_offline(False)
        login(*B); pg.wait_for_timeout(1500)   # B signs in while A's order is still in the queue
        pg.reload(); pg.wait_for_selector('nav button:has-text("خروج")'); pg.wait_for_timeout(2500)   # app start flushes the queue under B's token (the old bug)
        tb, ta = token(*B), token(*A)
        check("B's login did NOT submit A's order (no orders for either)", orders_of(tb) == 0 and orders_of(ta) == 0)
        check("A's order is still waiting in the queue", len(queue()) == 1)
        pg.click('nav button:has-text("طلباتي")'); pg.wait_for_timeout(1000)   # B has no orders, so the page is legitimately empty
        check("B does not see A's pending order in the UI", 'بانتظار الإرسال' not in pg.inner_text('#app'))
        pg.click('nav button:has-text("خروج")'); pg.wait_for_selector('input[placeholder^="رقم الهاتف"]')

        login(*A)
        check('queue drained after A signs in again', until(lambda: len(queue()) == 0))
        check('when A signs in again the queued order is sent exactly once', orders_of(ta) == 1 and orders_of(tb) == 0)
        b.close()
finally:
    srv.terminate()
check('no JS errors', not errors)
if errors: print(errors)
sys.exit(0 if all(ok) else 1)
