import unittest
import importlib
import uuid
from unittest.mock import patch
from pathlib import Path
from orchestration.owner_settings import set_timezone
class TimezoneTests(unittest.TestCase):
 def test_invalid_is_rejected_without_database(self):
  self.assertEqual((False,"INVALID_TIMEZONE"), set_timezone("a","Not/A_Zone"))
 def test_routes_exist_and_ui_uses_csrf(self):
  s=Path("dashboard/server.py").read_text(encoding="utf8"); j=Path("dashboard/static/js/app.js").read_text(encoding="utf8")
  self.assertIn('/api/owner/timezone',s); self.assertIn('cl-timezone-save',j); self.assertIn('X-DOOM-CSRF',j)
 def test_postgres_save_reload_restart_and_owner_isolation(self):
  import orchestration.owner_settings as settings
  a="v1431_test_owner_"+uuid.uuid4().hex[:16]; b="v1431_test_owner_"+uuid.uuid4().hex[:16]
  try:
   self.assertEqual((True,"SAVED"), settings.set_timezone(a,"Asia/Kolkata"))
   self.assertEqual((True,"SAVED"), settings.set_timezone(b,"UTC"))
   self.assertEqual("Asia/Kolkata",settings.get_timezone(a)); self.assertEqual("UTC",settings.get_timezone(b))
   settings=importlib.reload(settings)
   self.assertEqual("Asia/Kolkata",settings.get_timezone(a))
  finally:
   settings.delete_test_owner(a); settings.delete_test_owner(b)
