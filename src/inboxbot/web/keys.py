from aiogram import Bot
from aiohttp import web

from ..classify import Rules
from ..repo import Repo

REPO = web.AppKey('repo', Repo)
BOT = web.AppKey('bot', Bot)
RULES = web.AppKey('rules', Rules)
USER = web.RequestKey('user', dict)
TZ = web.AppKey('tz', str)
