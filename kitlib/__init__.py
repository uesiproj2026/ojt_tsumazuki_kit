"""業務手順×つまずきマップ キットの共通モジュール。

登録スクリプト（tools/register.py）とStreamlitアプリ（app/streamlit_app.py）は、
どちらもこのモジュールを通してSQLiteを読み書きする。登録の入口を1か所にまとめることで、
どのAIが作ったJSONでも、同じ検証を通ったものだけがDBに入る。
"""

KIT_VERSION = "1.0.0"
