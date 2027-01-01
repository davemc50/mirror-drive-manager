#!/usr/bin/env python3
"""Clicks through the app inside a real DSM, on virtual drives. Needs playwright and a TEST NAS with the package enabled.
  DSM_URL=https://nas:5001 DSM_USER=.. DSM_PASSWORD=.. NAS_SSH=root@nas python3 tests/test_ui.py [folder for screenshots]"""
import os, subprocess, sys, time
from playwright.sync_api import sync_playwright
U, SHOT = os.environ['DSM_URL'], sys.argv[1] if len(sys.argv) > 1 else ''
res, errs = [], []


def ok(c, what):
    res.append((bool(c), what))
    print('  %s %s' % ('PASS' if c else 'FAIL', what), flush=True)


def nas(c):
    p = subprocess.run(['ssh', os.environ['NAS_SSH'], c], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=400)
    return p.stdout.decode()


def main():
    print(nas('bash /root/mdm/tests/lab.sh up shr').splitlines()[-1])
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get('CHROME') or None, args=['--no-sandbox'])
        c = b.new_context(ignore_https_errors=True, viewport=dict(width=1400, height=860))
        g = c.new_page()
        g.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        g.on('pageerror', lambda e: errs.append(str(e)))
        r = g.request.post(U + '/webapi/entry.cgi', form=dict(api='SYNO.API.Auth', version='7', method='login', account=os.environ['DSM_USER'], passwd=os.environ['DSM_PASSWORD'], session='webui', enable_syno_token='yes')).json()
        assert r.get('success'), 'DSM login failed'
        g.goto(U + '/')
        g.wait_for_function("window.SYNO&&SYNO.SDS&&SYNO.SDS.AppLaunch&&SYNO.SDS.Session&&SYNO.SDS.Session.SynoToken", timeout=60000)
        g.wait_for_timeout(4000)
        del errs[:]                                              # DSM's own start-up noise
        g.evaluate("SYNO.SDS.AppLaunch('MirrorDriveManager.Instance')")
        g.wait_for_selector('iframe[title="Mirror Drive Manager"]')
        f, el = g.frame_locator('iframe[title="Mirror Drive Manager"]'), g.locator('iframe[title="Mirror Drive Manager"]')
        js = lambda code: next(x for x in g.frames if '/index.html?v=' in x.url).evaluate(code)
        see = lambda t, s=20: f.get_by_text(t).first.wait_for(timeout=s * 1000)

        def shot(n):
            if SHOT:
                g.wait_for_timeout(300)
                el.screenshot(path='%s/%s.png' % (SHOT, n))

        def there(sel, s=30):
            try:
                f.locator(sel).first.wait_for(timeout=s * 1000)
                return True
            except Exception:
                return False
        see('Lab mode')
        ok(True, 'the app opens in DSM and shows lab mode')
        shot('overview')
        for v in ('overview', 'storage', 'drives', 'layout', 'cache', 'wizards', 'speed', 'wipe', 'activity', 'log', 'history', 'about'):
            f.locator('#nav [data-v=%s]' % v).click()
            g.wait_for_timeout(700)
            ok(js("document.querySelector('#main').scrollWidth<=document.querySelector('#main').clientWidth+1") and f.locator('#main').inner_text().strip(), v + ' shows, and nothing runs off the side')
        # a refusal explains itself, in red
        js("MDM.act('disk.zerofill',{disk:'LAB-A'})")
        ok(there('.dlg .note.bad:has-text("in use by md20")') and f.locator('.dlg footer .red').is_disabled(), 'wiping a drive in use: refused with the reason, in red')
        shot('refused')
        g.keyboard.press('Escape')
        # a wipe, by the book
        f.locator('#nav [data-v=wipe]').click()
        f.locator('.row:has-text("LAB-E") button:has-text("Zero-fill")').click()
        w = f.locator('.ask input')
        w.wait_for()
        run = f.locator('.dlg footer .red')
        ok(run.is_disabled(), 'the wipe button stays off until the word is typed')
        w.fill('wipe')
        ok(run.is_disabled(), 'a wrong word does not help')
        ok('Takes' in f.locator('.dlg footer').inner_text(), 'the time estimate is shown first: ' + f.locator('.dlg footer .grow').inner_text().replace('\n', ' '))
        w.fill('WIPE AB-E')
        shot('confirm')
        run.click()
        ok(there('.dlg .note.ok', 90), 'the wipe ends in green')
        shot('done')
        f.locator('.dlg footer button:has-text("Close")').click()
        ok(there('.row:has-text("LAB-E") .ok:has-text("zero bytes written")'), 'the list shows the marker')
        # notes are text, never HTML
        f.locator('#nav [data-v=drives]').click()
        js("document.querySelectorAll('.row.click')[4].click()")
        f.locator('button:has-text("Add a note"), button:has-text("Notes (")').first.click()
        f.locator('.dlg textarea').fill('<img src=x onerror="window.HACKED=1"> arrived Friday')
        f.locator('.dlg footer .go').click()
        ok(there('.row:has-text("<img src=x")') and not js('window.HACKED'), 'a note with HTML in it stays text')
        shot('drives')
        # the long-tail wizard, start to end
        f.locator('#nav [data-v=wizards]').click()
        f.locator('.tile:has-text("Reclaim a long tail")').click()
        f.locator('li.next .go').click()
        f.locator('.ask input').fill('SHRINK')
        shot('wizard-plan')
        f.locator('.dlg footer .b').last.click()
        ok(there('.dlg .note.ok', 90), 'wizard: the volume is off the tail')
        f.locator('.dlg footer button:has-text("Close")').click()
        ok(there('li.next:has-text("Remove the empty tail array")', 20), 'wizard: moves on to the next step by itself')
        shot('wizard')
        f.locator('li.next .go').click()
        f.locator('.ask input').fill('REMOVE MD21')
        f.locator('.dlg footer .b').last.click()
        ok(there('.dlg .note.ok', 60), 'wizard: the tail array is gone')
        f.locator('.dlg footer button:has-text("Close")').click()
        # failures are red
        f.locator('#nav [data-v=activity]').click()
        ok(there('.row:has-text("Remove empty array") .ok:has-text("Finished")'), 'the activity list has it in green')
        f.locator('#nav [data-v=log]').click()
        ok(there('.log code:has-text("mdadm --stop /dev/md21")') and there('.log code:has-text("vgreduce vglab /dev/md21")'), 'the log has the exact commands')
        shot('log')
        f.locator('#nav [data-v=history]').click()
        ok(there('.row:has-text("LAB-E"):has-text("arrived Friday")'), 'drive history has the drive and its note')
        # keyboard: escape closes, focus comes back; menus open
        f.locator('#nav [data-v=storage]').click()
        f.locator('button[aria-label="Actions for md20"]').click()
        ok(there('.menu button.no') and there('.menu button:has-text("Check (scrub)")'), 'the menu lists actions, impossible ones greyed')
        f.locator('.menu button:has-text("Checksums on every drive")').click()
        ok(there('.dlg .note.warn:has-text("dm-integrity")'), 'what DSM can not do is explained')
        g.keyboard.press('Escape')
        g.set_viewport_size(dict(width=900, height=620))
        g.wait_for_timeout(1500)
        for v in ('overview', 'storage', 'drives', 'layout', 'log'):
            js("MDM.go('%s')" % v)
            g.wait_for_timeout(500)
            ok(js("document.querySelector('#main').scrollWidth<=document.querySelector('#main').clientWidth+1"), v + ' fits a small window')
        b.close()
    print(nas('bash /root/mdm/tests/lab.sh check'))
    ok('data intact' in nas('bash /root/mdm/tests/lab.sh check'), 'files on the lab volume are intact')
    ok(not errs, 'no browser errors ' + ' | '.join(errs)[:600])


try:
    main()
except Exception as e:
    ok(False, 'stopped: %s' % str(e)[:700])
finally:
    nas('bash /root/mdm/tests/lab.sh down')
bad = [w for o, w in res if not o]
print('\n%d passed, %d failed' % (len(res) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
