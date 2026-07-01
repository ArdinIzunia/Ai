import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.argv = ["proto"]
import importlib.util
spec = importlib.util.spec_from_file_location("pw", os.path.join(os.getcwd(), "proto_webengine.py"))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from PyQt6.QtWidgets import QApplication, QMainWindow
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtCore import QUrl, QTimer
app = QApplication.instance() or QApplication(sys.argv)
win = QMainWindow()
view = QWebEngineView()
channel = QWebChannel()
bridge = mod.Bridge()
channel.registerObject("bridge", bridge)
view.page().setWebChannel(channel)
view.load(QUrl.fromLocalFile(os.path.join(os.getcwd(), "proto.html")))
win.setCentralWidget(view)
win._view=view; win._channel=channel; win._bridge=bridge
win.resize(1400,900); win.show()
errors=[]
def onjs(lvl,msg,line,src): errors.append("[%s] %s"%(lvl,msg))
view.page().javaScriptConsoleMessage = onjs
def step1():
    def c(res): print("get_state -> base:", len(res.get("base",[])) if isinstance(res,dict) else "?")
    view.page().runJavaScript("JSON.parse(bridge.get_state()).base.length", c)
    QTimer.singleShot(800, stats_page)
def stats_page():
    view.page().runJavaScript("go('Stats')")
    QTimer.singleShot(800, grab_stats)
def grab_stats():
    view.page().runJavaScript("document.getElementById('statsContent').innerText", lambda r: print("statsContent:", repr(r)[:120]))
    win.grab().save("SCREEN_STATS.png")
    print("скрин Stats сохранён")
    QTimer.singleShot(300, gal_page)
def gal_page():
    view.page().runJavaScript("go('Gal')")
    QTimer.singleShot(1500, grab_gal)
def grab_gal():
    view.page().runJavaScript("document.getElementById('galGrid').innerText", lambda r: print("galGrid:", repr(r)[:150]))
    win.grab().save("SCREEN_GAL.png")
    print("скрин Gal сохранён")
    QTimer.singleShot(300, gen_page)
def gen_page():
    view.page().runJavaScript("go('Gen')")
    QTimer.singleShot(600, grab_gen)
def grab_gen():
    win.grab().save("SCREEN_GEN.png")
    print("скрин Gen сохранён")
    print("=== JS ошибки (%d) ==="%len(errors))
    for e in errors[:25]: print(" ", e)
    app.quit()
QTimer.singleShot(2500, step1)
app.exec()
