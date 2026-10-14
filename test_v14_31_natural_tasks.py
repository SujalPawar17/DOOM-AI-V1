from orchestration.natural_tasks import parse_task_query


def test_task_list_and_explicit_id_status_are_deterministic():
    assert parse_task_query("show my tasks") == ("LIST", "")
    assert parse_task_query("What is the status of task task_123_abc?") == ("STATUS", "task_123_abc")


def test_ambiguous_task_references_do_not_become_commands():
    assert parse_task_query("cancel that task") == ("", "")
    assert parse_task_query("create a task to finish report") == ("CREATE", "finish report")
    assert parse_task_query("cancel my task task_123_abc") == ("CANCEL", "task_123_abc")
