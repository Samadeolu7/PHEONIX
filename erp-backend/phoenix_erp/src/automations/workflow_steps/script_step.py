"""
Script Execution Step Handler

Script steps are disabled: executing user-written Python on the server is not
safe. The handler is kept registered so existing templates fail with a clear
message instead of an unknown-step-type error.
"""
from typing import Dict, Any
import logging

from .base import BaseStepHandler

logger = logging.getLogger(__name__)

SCRIPT_STEP_DISABLED_MESSAGE = (
    'Script steps are disabled for security reasons. '
    'Use calculation, variable or condition steps instead.'
)


class ScriptStepHandler(BaseStepHandler):
    """Refuses to run anything; see module docstring."""

    def execute(self, step: dict, run, context: dict) -> Dict[str, Any]:
        logger.warning(
            f"Script step '{step.get('id')}' refused: script steps are disabled"
        )
        return {
            'success': False,
            'error': SCRIPT_STEP_DISABLED_MESSAGE,
        }
