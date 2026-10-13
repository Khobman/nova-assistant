"""All of Nova's abilities. To add one: write a Tool subclass and list it here."""
from .base import ActionPlan, Context, Source, Tool, ToolBox, ToolError, ToolResult
from .apps import ListWindows, OpenApp, SwitchToApp
from .files import (CopyFiles, CreateFolder, DeleteFiles, ExtractZip, FindFiles, ListFolder, MoveFiles,
                    OpenFile, OpenFolder, RenameItem, UndoJournal, UndoLastChange)
from .talk import AskUser, TellUser
from .web import (GoogleSearch, OpenSourceLink, OpenUrl, OpenWebsite, ReadWebpage, WebSearch, YoutubeSearch)

CATEGORY_ORDER = ["Apps & windows", "Websites & search", "Research", "Files", "Talking with you"]


def default_toolbox() -> ToolBox:
    return ToolBox([
        OpenApp(), SwitchToApp(), ListWindows(),
        OpenWebsite(), OpenUrl(), OpenSourceLink(), GoogleSearch(), YoutubeSearch(),
        WebSearch(), ReadWebpage(),
        FindFiles(), ListFolder(), OpenFile(), OpenFolder(), CreateFolder(), ExtractZip(),
        MoveFiles(), CopyFiles(), RenameItem(), DeleteFiles(), UndoLastChange(),
        TellUser(), AskUser(),
    ])


__all__ = ["ActionPlan", "Context", "Source", "Tool", "ToolBox", "ToolError", "ToolResult", "UndoJournal",
           "default_toolbox", "CATEGORY_ORDER"]
