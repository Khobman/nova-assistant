"""Nova's security layer. See SECURITY.md for the full design and threat model."""
from .policy import Tier, register
from .guard import SecurityGuard, Decision, CONFIRM_ANY, CONFIRM_NO_VOICE, CONFIRM_BUTTON
from .integrity import TrustStore, Change
from .audit import AuditLog
from .environment import is_elevated, SingleInstance
from .files import FileScope, ScopeError, known_folders
from .net import SafeFetcher, FetchError

__all__ = ["Tier", "register", "SecurityGuard", "Decision", "CONFIRM_ANY", "CONFIRM_NO_VOICE",
           "CONFIRM_BUTTON", "TrustStore", "Change", "AuditLog", "is_elevated", "SingleInstance",
           "FileScope", "ScopeError", "known_folders", "SafeFetcher", "FetchError"]
