"""`stemcore` だけを読み込んで、エラーの文を 1 つ作る（M7-dict の条件 4。`tests/test_i18n.py` が別のプロセスで回す）。
`app` が読み込まれていないことも、同じ出力で知らせる。

引数: 言語の名前（省略できる）。付けると、その言語を明示して辞書を読む（日本語の字を見る試験が、設定の言語に左右されない
ように使う）。付けないと、設定（`[i18n] language`）どおりの言語で読む（設定どおりに動くかを見る試験が使う）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from stemcore import decode, i18n  # noqa: E402
from stemcore.errors import StemError  # noqa: E402

if len(sys.argv) > 1:
    i18n.use(sys.argv[1])

try:
    decode.build_args("ffmpeg", "song.xyz")
    message = None
except StemError as e:
    message = e.message
loaded = sorted(m for m in sys.modules if m == "app" or m.startswith("app."))
print(json.dumps({"message": message, "app_modules": loaded, "language": i18n.active().language}, ensure_ascii=False))
