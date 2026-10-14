import asyncio, importlib, unittest, uuid
from unittest.mock import patch
import orchestration.owner_tasks as registry
from types import SimpleNamespace
class OwnerTaskRegistryTests(unittest.TestCase):
 def test_postgres_binding_owner_isolation_restart_and_no_reassignment(self):
  a="v1431_task_test_"+uuid.uuid4().hex[:16]; b="v1431_task_test_"+uuid.uuid4().hex[:16]; task="task_test_"+uuid.uuid4().hex
  try:
   self.assertTrue(registry.bind(a,task)); self.assertTrue(registry.owns(a,task)); self.assertFalse(registry.owns(b,task)); self.assertFalse(registry.bind(b,task))
   r=importlib.reload(registry); self.assertTrue(r.owns(a,task)); self.assertFalse(r.owns(b,task))
  finally: registry.delete_test_owner(a); registry.delete_test_owner(b)
 def test_failure_does_not_authorize(self):
  with patch("database.postgres_db.postgres_manager.get_connection",side_effect=RuntimeError("down")):
   self.assertFalse(registry.bind("v1431_task_test_x","task_x")); self.assertFalse(registry.owns("v1431_task_test_x","task_x"))
 def test_private_route_owner_gate_precedes_task_lookup(self):
  import dashboard.server as dash
  req=object()
  with patch.object(dash,"session_of",return_value={"owner_id":"owner_b"}), patch("orchestration.owner_tasks.owns",return_value=False), patch.object(dash.task_engine,"get_task_by_id") as lookup:
   with self.assertRaises(Exception): dash._private_owned_task(req,"task_a")
  lookup.assert_not_called()
 def test_legacy_global_routes_are_quarantined(self):
  from pathlib import Path
  source=Path("dashboard/server.py").read_text(encoding="utf8")
  self.assertGreaterEqual(source.count("Legacy global task API is quarantined"),8)
 def test_private_resume_requires_a_real_checkpoint(self):
  import dashboard.server as dash
  task=SimpleNamespace(task_id="task_a",resume_available=True,checkpoint={"task_id":"task_a"},status=dash.TaskStatus.CREATED)
  with patch.object(dash,"_private_owned_task",return_value=task), patch.object(dash.task_engine,"resume_task") as resume:
   with self.assertRaises(Exception) as caught: asyncio.run(dash.private_task_resume(object(),"task_a"))
  self.assertEqual(getattr(caught.exception,"status_code",None),409); resume.assert_not_called()
 def test_private_rejection_requires_pending_approval(self):
  import dashboard.server as dash
  task=SimpleNamespace(task_id="task_a",status=dash.TaskStatus.CREATED,pending_tool_call=None)
  with patch.object(dash,"_private_owned_task",return_value=task), patch.object(dash.task_engine,"cancel_task") as cancel:
   with self.assertRaises(Exception) as caught: asyncio.run(dash.private_task_reject(object(),"task_a"))
  self.assertEqual(getattr(caught.exception,"status_code",None),404); cancel.assert_not_called()
 def test_private_pending_approval_and_rejection_remain_owner_bound(self):
  import dashboard.server as dash
  task=SimpleNamespace(task_id="task_a",status=dash.TaskStatus.WAITING_FOR_APPROVAL,pending_tool_call={"operation_token":"fixture-token"})
  with patch.object(dash,"_private_owned_task",return_value=task), patch.object(dash,"session_of",return_value={"owner_id":"owner_a","session_id_hash":"session_a"}), patch.object(dash.task_engine,"approve_task_action",return_value=(True,"Approved")) as approve:
   response=asyncio.run(dash.private_task_approve(object(),"task_a"))
  self.assertTrue(response["ok"]); approve.assert_called_once_with("task_a",operation_token="fixture-token",approver_owner="owner_a",approver_session="session_a")
  with patch.object(dash,"_private_owned_task",return_value=task), patch.object(dash.task_engine,"cancel_task") as cancel:
   response=asyncio.run(dash.private_task_reject(object(),"task_a"))
  self.assertTrue(response["ok"]); cancel.assert_called_once_with("task_a",reason="Owner rejected pending task")
