"""Public operations and values owned by the administration capability."""

from typing import TYPE_CHECKING

from limn.platform.on_demand import load_contract

if TYPE_CHECKING:
    from .command_help_parse import command_help as command_help
    from .demo_service import run_demo as run_demo
    from .doctor_application import cmd_doctor as cmd_doctor
    from .document_claims_service import startup_claims as startup_claims
    from .earlier_state_service import earlier_lines as earlier_lines
    from .home_claims_application import (
        instances_serving as instances_serving,
        paper_claimed as paper_claimed,
        papers_elsewhere as papers_elsewhere,
    )
    from .home_import_application import (
        HomeTools as HomeTools,
        cmd_home_import as cmd_home_import,
        confirmed as confirmed,
    )
    from .home_setup_application import (
        chosen_home as chosen_home,
        cmd_home_init as cmd_home_init,
        instance_at as instance_at,
    )
    from .instance_config_store import CliError as CliError, config_dir as config_dir
    from .members import cmd_member as cmd_member
    from .migrate import main as migrate_main
    from .serve_documents import (
        doc_awaiting_map_line as doc_awaiting_map_line,
        doc_start_line as doc_start_line,
        docs_of as docs_of,
        pick_documents as pick_documents,
        run_doc_builds as run_doc_builds,
        run_pairs as run_pairs,
        served_files as served_files,
    )
    from .skill_agents_service import (
        has_agent_skill as has_agent_skill,
        has_limns_skill as has_limns_skill,
        install_agent_skills as install_agent_skills,
    )
    from .skill_refresh_service import refresh_installed_skills as refresh_installed_skills
    from .skill_service import cmd_skill as cmd_skill
    from .state_folder_application import state_troubles as state_troubles
    from .state_folder_service import trouble_lines as trouble_lines
    from .token_files import repository_refusal as repository_refusal
    from .token_state import AgentOf as AgentOf, token_create as token_create, token_revoke as token_revoke
    from .tokens import cmd_token as cmd_token, temporary_token as temporary_token
    from .update_http import viewer_update_routes as viewer_update_routes
    from .update_journal_store import manual_update_lock as manual_update_lock
    from .update_schedule_service import cmd_auto_update as cmd_auto_update
    from .wait_command_service import cmd_wait as cmd_wait

__all__ = [
    "HomeTools",
    "chosen_home",
    "cmd_home_import",
    "cmd_home_init",
    "confirmed",
    "instance_at",
    "AgentOf",
    "instances_serving",
    "paper_claimed",
    "papers_elsewhere",
    "token_create",
    "token_revoke",
    "doc_awaiting_map_line",
    "doc_start_line",
    "CliError",
    "cmd_auto_update",
    "cmd_doctor",
    "command_help",
    "manual_update_lock",
    "cmd_member",
    "cmd_skill",
    "cmd_token",
    "cmd_wait",
    "config_dir",
    "docs_of",
    "earlier_lines",
    "has_agent_skill",
    "has_limns_skill",
    "install_agent_skills",
    "migrate_main",
    "pick_documents",
    "refresh_installed_skills",
    "repository_refusal",
    "run_demo",
    "run_doc_builds",
    "run_pairs",
    "served_files",
    "startup_claims",
    "state_troubles",
    "temporary_token",
    "trouble_lines",
    "viewer_update_routes",
]

_EXPORTS = {
    "HomeTools": ("home_import_application", "HomeTools"),
    "chosen_home": ("home_setup_application", "chosen_home"),
    "cmd_home_import": ("home_import_application", "cmd_home_import"),
    "cmd_home_init": ("home_setup_application", "cmd_home_init"),
    "confirmed": ("home_import_application", "confirmed"),
    "instance_at": ("home_setup_application", "instance_at"),
    "AgentOf": ("token_state", "AgentOf"),
    "instances_serving": ("home_claims_application", "instances_serving"),
    "paper_claimed": ("home_claims_application", "paper_claimed"),
    "papers_elsewhere": ("home_claims_application", "papers_elsewhere"),
    "token_create": ("token_state", "token_create"),
    "token_revoke": ("token_state", "token_revoke"),
    "run_demo": ("demo_service", "run_demo"),
    "command_help": ("command_help_parse", "command_help"),
    "cmd_auto_update": ("update_schedule_service", "cmd_auto_update"),
    "cmd_doctor": ("doctor_application", "cmd_doctor"),
    "manual_update_lock": ("update_journal_store", "manual_update_lock"),
    "doc_awaiting_map_line": ("serve_documents", "doc_awaiting_map_line"),
    "doc_start_line": ("serve_documents", "doc_start_line"),
    "CliError": ("instance_config_store", "CliError"),
    "config_dir": ("instance_config_store", "config_dir"),
    "has_agent_skill": ("skill_agents_service", "has_agent_skill"),
    "has_limns_skill": ("skill_agents_service", "has_limns_skill"),
    "install_agent_skills": ("skill_agents_service", "install_agent_skills"),
    "repository_refusal": ("token_files", "repository_refusal"),
    "cmd_member": ("members", "cmd_member"),
    "cmd_token": ("tokens", "cmd_token"),
    "temporary_token": ("tokens", "temporary_token"),
    "refresh_installed_skills": ("skill_refresh_service", "refresh_installed_skills"),
    "cmd_skill": ("skill_service", "cmd_skill"),
    "cmd_wait": ("wait_command_service", "cmd_wait"),
    "earlier_lines": ("earlier_state_service", "earlier_lines"),
    "docs_of": ("serve_documents", "docs_of"),
    "migrate_main": ("migrate", "main"),
    "pick_documents": ("serve_documents", "pick_documents"),
    "run_doc_builds": ("serve_documents", "run_doc_builds"),
    "run_pairs": ("serve_documents", "run_pairs"),
    "served_files": ("serve_documents", "served_files"),
    "viewer_update_routes": ("update_http", "viewer_update_routes"),
    "state_troubles": ("state_folder_application", "state_troubles"),
    "trouble_lines": ("state_folder_service", "trouble_lines"),
    "startup_claims": ("document_claims_service", "startup_claims"),
}


def __getattr__(name: str) -> object:
    """Load only the requested public operation without initializing unrelated adapters."""
    return load_contract(__name__, _EXPORTS, name)
