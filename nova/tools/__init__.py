"""All of Nova's abilities. To add one: write a Tool subclass and list it here."""
from .base import ActionPlan, Context, Source, Tool, ToolBox, ToolError, ToolResult
from .apps import ListWindows, OpenApp, SwitchToApp
from .browse import (BrowserBack, BrowserClick, BrowserFind, BrowserLook, BrowserOpen, BrowserPress, BrowserRead,
                     BrowserScroll, BrowserSelect, BrowserSignIn, BrowserType)
from .desktop import AppClick, AppLook, AppPress, AppType
from .media import PickOnPage, SpotifyControl, SpotifyPlay, StreamPlay, VideoControl, YoutubePlay
from .info import LookAtScreen, NowPlaying, Weather
from .personal import CancelReminder, Forget, ListReminders, Recall, Remember, SetAlarm, SetReminder, SetTimer
from .files import (CopyFiles, CreateFolder, DeleteFiles, ExtractZip, FindFiles, ListFolder, MoveFiles,
                    OpenFile, OpenFolder, RenameItem, UndoJournal, UndoLastChange)
from .search import MediaControl, OpenSettingsPage, SearchIn
from .talk import AskUser, TellUser
from .web import (GoogleSearch, OpenSourceLink, OpenUrl, OpenWebsite, ReadWebpage, WebSearch, YoutubeSearch)

CATEGORY_ORDER = ["Music & video", "Timers, reminders & memory", "Your screen", "Weather & info", "Apps & windows", "Websites & search", "Browse websites", "Use apps", "Research", "Files",
                  "Talking with you"]


def default_toolbox() -> ToolBox:
    return ToolBox([
        SpotifyPlay(), SpotifyControl(), YoutubePlay(), StreamPlay(), PickOnPage(), VideoControl(), NowPlaying(),
        SetTimer(), SetReminder(), SetAlarm(), ListReminders(), CancelReminder(), Remember(), Recall(), Forget(),
        LookAtScreen(), Weather(),
        OpenApp(), SwitchToApp(), ListWindows(), MediaControl(), OpenSettingsPage(),
        OpenWebsite(), OpenUrl(), OpenSourceLink(), GoogleSearch(), YoutubeSearch(), SearchIn(),
        BrowserOpen(), BrowserLook(), BrowserRead(), BrowserClick(), BrowserType(), BrowserPress(), BrowserScroll(),
        BrowserBack(), BrowserSelect(), BrowserFind(), BrowserSignIn(),
        AppLook(), AppClick(), AppType(), AppPress(),
        WebSearch(), ReadWebpage(),
        FindFiles(), ListFolder(), OpenFile(), OpenFolder(), CreateFolder(), ExtractZip(),
        MoveFiles(), CopyFiles(), RenameItem(), DeleteFiles(), UndoLastChange(),
        TellUser(), AskUser(),
    ])


__all__ = ["ActionPlan", "Context", "Source", "Tool", "ToolBox", "ToolError", "ToolResult", "UndoJournal",
           "default_toolbox", "CATEGORY_ORDER"]
