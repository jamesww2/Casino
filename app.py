"""Royal Blackjack Casino — playable web version.

Converted from the original terminal game (print/input menus) into a Flask
website so Render/gunicorn can actually serve it: ``gunicorn app:app`` now
finds a real WSGI callable named ``app``.

Storage
-------
The terminal version rewrote its own source file to save accounts. That does
not work on Render (ephemeral filesystem, concurrent web requests), so state
now lives in a database:

* ``DATABASE_URL`` set  -> Postgres (via psycopg). Use this on Render for
  accounts/balances that survive redeploys.
* ``DATABASE_URL`` unset -> local SQLite file (``casino.db``), fine for
  local development, but data resets when Render replaces the filesystem.

Security notes
--------------
* No account password hashes are committed in this file. The legacy ADMIN /
  JamesWW2 balances are seeded (see ``default_state``) but their old
  passwords are *not* carried over, because the old hashes were in a public
  repo and the old ADMIN password was guessable from the code.
* Set ``ADMIN_PASSWORD`` in the environment to enable the ADMIN login, then
  use the admin panel to set a new password for JamesWW2.
* Set ``SECRET_KEY`` in the environment on Render so sessions survive
  restarts.
"""

import hashlib
import json
import copy
import os
import random
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from jinja2 import DictLoader

# =====================================================
# GAME SETTINGS (preserved from the terminal version)
# =====================================================
VIP_PRICE = 45000
VIP_PURCHASE_BONUS = 10000
VIP_DAILY_BONUS = 2500
VIP_SHOP_DISCOUNT = 0.75
VIP_DAILY_REFUND_CAP = 5000
VIP_EVENT_WEEKDAY = 5  # Saturday
VIP_EVENT_MULTIPLIER = 3

# Pirate Token (Fortnite Pirate Shop Token): 5% drop chance on a win.
# Redeem one for $50,000 for yourself or give the $50,000 to a friend.
PIRATE_TOKEN_CHANCE = 0.05
PIRATE_TOKEN_VALUE = 50000
PIRATE_TOKEN_IMAGE = (
    "data:image/webp;base64,"
    "UklGRlY/AABXRUJQVlA4WAoAAAAQAAAA/wAA/wAAQUxQSBodAAAB/yckSPD/eGtEpO4TDgOgbZuAHMUu6P+DPZJ+ENH/Cbje6n79"
    "yv+xbaGqPvJSADKfTxpnCQDy98XVaJMLoH0QABaZDWjtd+aIhU0gswFvnicTngE0OwD0ne8rOtNbwK52cjvv6F1bABjRGrCxs6JT"
    "ioWk1gIE+sGArT3niSSvi7an2Gli8Wg+EcmEBJI+PNIEwDXpSxILyy5SEhGvfPLcIIAXHiBJ+yHZ0QkAB1qMRSd7XwGxZExj9UzD"
    "9rTutHHQGTFcTSd2x9g9ETUk5CYAST5BAa0qIcEAHBGKiNhJEcgqEoQ9LXeYRkmE5w+QmeNnUbNd75A5fFBfrMvW8rux/Qx6xWDQ"
    "tpGkJPxZ7zN7OgIRMQGM/TObtLeobPMVl+WDtMAtOXMHRGWOua5moEsFAp1QA+QYBMhekrmQRwi8CwLZWiBDvVDjabkvHkqRivKh"
    "Uh8VhtGkglwJoCbQkaLQEcRWgOQ6Vg/FQ6EDkVCnQCBOZRUCVQh4gZgCQeyTe42ukgmocSwfprrJnFeyLXusmn3r941927Zdt7Ft"
    "W6U0ULJ7H+P9Nu+3X5lv8/8/ZoRYH0QCICj3p/kQEROAi9q2Y5JkPc/7vd/3I5Q2ymhjbNv2zBG2e5/a3qfe57ZtjW2zqt1dlY74"
    "/+89iMqIv/6IyDiNiAnwdNu2Gkm3bbUhMw9YzMzJ9Q9WcuXX5v0X1k4yM+V4Z5mZmZkZFwVzOESEu5u7ySTNOcfoCQNN8+KfxaZE"
    "REwA/6+nIClueoNCxDitabUN7xTTu8/faCpsahPv/WbIFOCUBp+mry0TB5vSSK9zm14kYlp33hZ7jesJbCojTBVncHpPLU5lgJMi"
    "rOPSI4ppTZymOZ60D6FNZ3ScJ25jVyxOZ17cEsBbk6BSTmMUsdMAlvNEiKmbiF6cLAA4PRtSl5QO6CVJTejMU9kuACydXpybPSzc"
    "zIukqYbiKHBOiBA0QTc3AP7Oiw88tH/UJVcnd9IgAKcNUiHiwXYSWmutuVYjs+L6PgDDK3d3+MjO89mL05ODw85FcRB1BWxqoDhH"
    "TTQ01mfW5leSox3D4H4WN1Y7Pzvt5D7doZNSYdHAnU+lQ+LzxZmzlxsHETU8d9vtpy+ulAfugIAaYqejOA1MVjbOX/DSHyTYFTw4"
    "3Z88+o8bN/dnSSAwnsyUyqQxe+tdCyWGDTIewB5A6fGNv/+UmXMGO3lRXJDm+t23zxpuHDvk3QNPenNgLOv4TF5EwJm0S5FBHRee"
    "dNcijjdk2bfQrIB8+9xm2C0Km4Z2JYpoLpefez6i3wAC5JbCANA6szXf7a71mLQDUQLDzMUXdADrM2KE1wCc336TH2cidh/FpfPP"
    "eFYPxxOjbyCM1z70DrWdkLAdZ/W5z+uh39g3Dm8AzN76Nj/taAjtMrhXf+FX7/UwcKl4xbEM4NO//XwgJO0w2frrHGDGxxUGoNfm"
    "Z61UdGIx7Zy+CICrucCyDOxt02fPGQp5QkH8zPYixrUwwN4UT4/dkycUSuKXZ+sXXGJZBldeN3+aZA7kiQQu5Btp7VYWhuy1vhry"
    "lDiRGNXrqlvNhTADgzffhU5KcPdQUMS1t1ZbXRhbr3xxOwQ9gQCEdi6/dXGsnb74uV+/f648eQjoF25ZWRx/0ehPfuzfxfPE0Z+u"
    "tjZSwMbb8p0faqZC8qRBuEbgigIce5yspU6EdsLoJ1vrAKxOZB+KUUCOAs3tRRGCu4eCl+5GlXm9UuxfQ+iyEEcV1g5+QYMKdk0C"
    "iz/8Vz/THELhUSgkz+eQxNgDCefEOWGtgNk5JbDdArM/+KHP/uCKkwHCs2iYgpZmCBIjS6IrFIqoSp3QborfM+0S+szX3VEUUDbT"
    "Fe4l3EEhEXww3sIvBBWpVqC5OMhb7Slhu8Ndb7/YjQAEIb9KlFKkUEhCWGBNeJQmAUELRUhmFwVeh1CjHWHmRU8OhhurvFrZCQUK"
    "NtQJQelUJC+S1SKQV0+xsJ3gruc0eoZjBRMDD8SmpmbYQm+UABSxrQHMUaNXvs6zLjJiyIZgpBRTNAdKAiBAJJRLiAlmNulu/atW"
    "gaENjTBsczgVOEAIix3bAoGpNPIJ987PPBxRQ6kZPOqk20CSBLdHg7dXBgcn2OwvXn3wu6iFTHVzAmuoZN8ajs7nTPKFO9KSWFDS"
    "5tBqc8ZxhVTzIiYsFgEzTqilJRjqabZJpReAaquLgHaGEDFJOcDybInalifBrg0uIYXV3BbH+wEAJ8eAc4mhrkKdIN1VXkOlxW1r"
    "XNoHIiYnBSAh80lEjfQgFIONq+OuvrVnLu9pNHAyUAPbnmBG1NfQmGxdBjTl21p9dsJoEZOQ8Nl87+z2YqqwGgHbkV152/Q6dpWI"
    "7cjZJ8WCkwGU9qs2n352OxC1ljoaT5lcRxNWfCtI7ri8rwabAETIG+9/+uxL3tGLgC4Rq7WWGbJcUsoRsu1EoOgm/mYAP/Njdw/J"
    "ScBQzj/jrrNGCCSXRb+eW0KCQ8cClTzkkG0BKMQOg7+m/c7f3nc2/kBn+vizmqpBDeQis76eW3iXq2Pok9sWYBaPmEu4823/RpBj"
    "DyjxtOenIDUIiTjN6L+fIbtvS5a+K7JKhBiccPHvf7+DYfy73h2/0KYDQN/YmW5MMwegLBxDN8gqSAhUcdP771eRCRDXfutsF57o"
    "N8kcY5ZjFGWktpeNCEW9oYb3ITYB8l977j7Eyw2gWu1A+oxpA6OrtBjSpSoBA2afJmMWQnDc3feeHsAYAPZhFQnVY6FBGEcH+tZh"
    "YT0Ex4c9V2w6o2HM/0s2JCklb1C/bfUyJ+aaCsito13Ekko9Gr029HuTWkBYgpOxQVgldx5PWXIvenVnj5jBshzG7WVpPmCGrW30"
    "x2B5b+I0LHsbF9QoLMihnnyiAUTyQk0gUaFpMMaWA7hC8JLltsXasxhdWCGumGlciYrID8DEzVxHSQxb/rywVopDOU6Zkk2M0byY"
    "NoZLmagpIc5Cx3VLsw+g4dTP/cufIwg52D8fTNcoEQU8QhsFFQbfghfFMcTE7C6fFGX+Sg+w3I5avhmv1t9rNhQD639eYYP2ahzn"
    "CFBUKYsaXCB6ZBi0C/JsbxxIcusZ8JVPXcyaqoO8I9k69n3HIzsMHChIpwcxEkAg2BGK62NPAK7UNg8rR2WxezN98goYeOm+u2PL"
    "DbD2sSmbBtrRhXIeeY8AEiDImsETXmniGLDxqHkhXCvJzdz3P/0nAlw9vnOaCyCA7gtvpdu8dCA4IOfhPQgCyIrBg04rrxLgFwo6"
    "WFWcf8cfi9loif/HqcWNJ1non389BiA1sKAMBteiUsWpiger4g+/L2C0qP/zb8QD2Lv/YFAhuq9fj30EsM9pwbfIqCwcoF50F+qq"
    "kp1/Gxk5Sij+l+6rJ//Zamqx/CLDsBn45Apse6seaFIdv2wKGx0yZP8JdmBlOWTxTXNxKHWvNYSIXcG+AF5yWAl9XisCnogbJRAb"
    "DN/3BFx4WoEK2l5ZIAJyHuSWGh2Ad9N0yhzj6Kh7GsG+89/3/HubIEfY9/1XPAl2BM+CHAaQcOhaAVLmlT6UPpkhDHiaOTOOCtF5"
    "Gkg/5+9ao1QAxDqZHboFjwaDJ8EpgNbOMBNtE1Y/qdljiVHV5OlAxu1a5AqxFwu7QXCSHTJfzuU4SLAHutPkY2gtj4pHimuxsBGh"
    "X1+L1ATsqg1jQBkxKUtbKtSgMZ3pQwdHoxL0FkOYO/E2wTxvYFe6gkCQnAlBglcIkj6GFKNgSOPiQev6ThnBO9DpU2E1R8kmWJqj"
    "jkHwDBCQFe1SoqKGcef87kE34o6OtyQgc72ohsy1UKVdEjRcHUc8MPR7sgk5ea3kgd3eaIjehsoTbkbQcpV8UPvE4BM8sT7YlV5/"
    "LBZ2A2qzOi8WMpgkNQBmHgQPMuBbvMiTYB9gzjDlDIUPgTQivpHfOjiIN4Df8pUVF8O2iLEvnkFxCCIz+gjZlWsjEeQsYKzSUDJg"
    "OYcCATyxIx65jmMJhwnwSG04DWHI4Nlp+0Kn6daj07tggppWIqOSHV0py2dM+hsyHCWzLOOXFnJdT/zSDIhKm4RDyZE10CuZElwj"
    "nsh7uvBIIfGZDeVlkBmHwa7tlXZorubk7CEqLiEn7wa4ZCCwLx7c0LdLGzIUZKfywrlGkNUlPYWKyyo9OCaQYeBIvxDQVewggHMC"
    "aprZcJFq6ek8a8u57LyBlWyUjDIdTLojYPjImQxHroULs+lqNm22YKgyjXFLMWj6wrHrhUQyy6OQDafitZaXG99ttXh6F6zEcoyD"
    "Id0e3dDwnknkADpceKrV3k6frgV1a7BqWlWN5NH6+oXgUvEoCMhsAeH3xxDhW6qi27nWzYVzqHhzjG8+qCzt1xh5Unl9JtW6NZdA"
    "A6tAR/y6xsXOJXgd3zWmVms2KFknwQqqbjKSZ+IVn71mULuz0EgEtebZAmAVasjoN70ZihC8hUu0rwzthdXJ1nNlrVzSRrVCh3x0"
    "XRlcbNEvh8Sp65a81EtaSzBWQVgjedjlkBAPZH68LLOS/bllpIhKWGp6qZVrLKHiUEYfrBynLOgswCfDllrLjcTViNT8NbVeBXbp"
    "A4LTgkLwSBYOnkEkGSMFCcsBcq2DpmeNIGwHVmcXefetSMmHlm5Bx/o1WIo9Uet0NlWpEdxyS93kzUgUIy2hLvDAG0S6gwCZIZ2X"
    "FKUCLRFNnX42KOrM5VJpVzHFu9EWwieWqc6ASxUIIGIFdWM2eKmRT+aonaIioLYmgNMCngRXGxUSZlvbo7WqUBCIokq0E2WNBLPI"
    "6jSIWq0E8nalfFCZB1CPRxT3ojBFHdmMT7VGlsxjjA5mf7K1klOvkfcIeI1r4CThgbIc7h4sC/BAGMud3JGsCyWdo67VNv7oSktG"
    "GM09iFoSgI8MMwQ2rowjQUDixwg4kMyYn8eicIggbxYIRmtbT/BgwThwLh/TcOfUsTgyVO4JhXRO8qLbIzeNJx8xvuGtmkmUoixL"
    "0FgF0AReHFRU4IqdnpVjT/iosnxwSDpeLZYGIQhjn6CqiHiqA4skbdQpdhBPgh8heDRd5/UGEEgvFwcHNHp6hQiaeoat+aABUcTP"
    "zp+ZRw83Vz6jnMc5a4cn3bp89J37HyrVB6+Ivz3o3h6KkGTL21tNNdTcM99y8IHlynR4CdDqnDu9lc62ip19OXS/N7tss/ecXWsW"
    "GPl4kHyca9fp15mtM3fccbp1+LmyxxDXX20lWG8D2JEOD4ITJELwJsGOuM76hzgs2cTYUBYc/OHj53tv/PA7Ty04ABwgBwJ2HMtn"
    "l8+8f/WLV791rbl29nR2tI5QStfb9uD57dm+P7W9tZLREw+CrCrgbexaPl4Xd7/+1S8+mi50zi/MWMaETOsoOecc0VB27v/Olf3s"
    "wsv+dPKHeYH4L5+L+dnZRktKKUIWiiTWClRKZC2a6KWRu48f3f5PAwLBBQJ4EPxZFty7at5FX9L1g4iRQrhSWDdagWSZ4XBh7Og1"
    "fNQg8V7ltaIQCYGKSgU4QlGW1nMHdGNeIZ0Sj/CzCMi9946E6iJRwxK06zr2hzcCwQuOTEwZcbNDf0/SrVXSSMlmS+kKLpMD77Us"
    "DIJAcOiAKobaql9dZTYU83Rik6Ye6TGsGu4uMEDCi9dXA2R8JxWyPg4Lqyr2Sos108m0GVoc63cZvJUwwpCKlyJZ1dvMXa+OVh/f"
    "riUAhZKs1eajGI5dP6QMFXcPiQBsTN5RdWRtoK1cLdzkiH8gVW55xM9bwouXUBiEtGQBAezTTgaH+lqQoRIJQbAceO12o/LD0BYF"
    "UAAjMFoAZLjsNCE1InC2Ba14EVpqH3zM/eOs4JRmECEQq42qt35hMOs2HeqcWC0IawPs7ES5bFbPjsSmE6YfHaZOauSDE1Qn+8m5"
    "8iVgn9OclFwGS7VmbXK7QLy2B9TeHSFL44Jr3VkDQ1L76LwUXaSW+7IqocoBJWdskB/TizG4b9WedV1woduzTF3NCJ7sFSxhGaBq"
    "xYs2lQtV272zVUmfNsYTl3u8QoPEoUCAhlVqn6YSukiyf7RK++ARR2yIy+1az6x9k+CDymfP+8KFfjm/t2p8Ewfw4ULEtWKHl/Qb"
    "HFuUqoijWdfHhWLrP1Hr0cboLsTqsmhvY2Cj9v5ZDi74+eOhUshDI9wfn2fVUio8cIqVJ+db4Vp286gS5owh1A/Vi7Gpjclnj/oH"
    "i7Vy9DCiijUhRucxIzgpfo7oMUjXozH7+cG8DEvvi/YTTVMF5NIId1zok/YZMfY57f5ZQhaP7hMDm+cMidG7Ge7zOwvGxqo4xx8d"
    "z7flPN14slk4twqmmLzWZdMIeCTMPb7bJVbThqef2kzPpEAjYH+YTRo6Y2xjY654uH+WWL7k4Z8367ZQjGPydpnxm3EK3D4+63A1"
    "g+itFdn2X4y7cVRyl1KM14O55HYr93A5mJQXGtVA7WTEYh8TtsuYzkKy7hIBN2A5s1mVUCOw16tLkADerCwYlo3ZC7PBk2F9CcmF"
    "ygwZKncHi1fJe2507mPU17T1PHVG1qeT/eW8Itoea4SHhwN9domut7HWIM6wZAnOGe5oMc3OVAXBDAC7vToFb4SVczHxm9mLjeCU"
    "vAWsd46ZVMgQbTdafeYmA5lnLLBRugFO4ap4lBgJGI/mOky2MoFCjPgyKBpGV30zO++UTmxknD7bKtGqHIEvfkpflkMeYnDCSqoC"
    "GO5JL/dQvcKgVv0YVMJQCiIzFxAlCkaTDmxHPTP05D0IBD8a2QecBZwHB3J1GF0z6d6rRoV0VdXBlfFzpL3sg1fzZPi4SwM4Oiz+"
    "op6Nqo7YOJQgEhwifgzb9tjskQRGd/Dsz+BghpGlhT8+qEYDcgbb0U/ZYvUEAft6Zz8QY4lRFtz4i3o07NlyJkEcCn6EnKieqSis"
    "sr/9kRI2UoaT3zmuV439RBqX5zOAB7Qn58wBYvL5D/6xGThaHF+7Xi2Z63g5SCB2mKnGjYWtikRO0xJlBNCyFdOvXm39hbdi93L6"
    "zmrI51J3AI1hu4RCn1pJA5Dnk/lvShG/wr1sYsY1VTFAOrkeBIfM0Irg7TaNvOeNoQsDWL8x/8pe3puEcG+FvXirWaXoxB/QmLnq"
    "Y7p6pgACugD5xYVv6IocuZuaWb5ORQJlKSAgSOzzYdZhBggE76Z+4Pncgm+naYlCtMWB4MnVWKTC/YhSXrypGSPAI9+mgXh/FdId"
    "uYtFHoJL09sFD5+PrdHtUcClDPe8ZuZe9AGsidnx60h6zODKH//EQxLRH0U7oktulFKGpFXeLIZ5ASyeX1/VgzR6QW8OOq+1rSPC"
    "/eVxMGnkXIJnN6985Y33RbnB3ugeFjIZAZC04uaadayUB1/P9Di1ONBoc23uIYxPEO6Lj2xgkG7810GxH/+/+3oAaxrbQGXoJWet"
    "9l7TvJkWRWzohiSZRAISnhwHAQeunnZ9CbsUEE33WlYL4/DG47P54YHgr888r4diwnq1qQixcdo2EFxqWGQ2F8ckeKKG+cQj4HKA"
    "wZ59GpAM8t1756dtZyI8+KMXXybMlgQ5p4Izet9p9qwsdamXjXj3piF1UYIHEhz5zvM2ZSE+o0nl6zoMwbP7B/PzNhU6Ax/5i3dN"
    "ogEwvM8Fgop57W2bEryoWyQZNQnHJNmYbSCA7n/1ObuMS1ISH/1lMNLdu/PjISVhBpBf/kw2W4q+DwqVTXYSGe5ipXmSUd/zz4/C"
    "DgkeEP0fPmqzEJeovvyzb8DhjSezdjEYMqBv/nO/MgE0dAWC+ublQq5SG6W+JBnb1MYjXHnlM7ek3hsuUemvPvbF9//t5vy07aII"
    "0e/c7OIdg6HtXQq2KkyY+UQWUOqHbMZWVbKcYQmeHP3r6XYRl2s8/sXP+8G/35+3qWAYK33aOPOu/s6QhIKLaHDJ16PhNOE5ZY+g"
    "YbtJI8G1/6PreQi7VNCQBSkPD4BwSLC1/iPv+5Vbn/OFXqgHkGY6nb7aavWDbJer3Swu3phrJkrCZyXpLVqkk7DszKX9/nj+lR/P"
    "gfqGJC05wRssXL5XuHh+MU1JPjABw7CSu1eVs2H6LV/kNZK7bGlcwozLqm0PyBxb1VpqppnDT8lUSaL5mi929SHCqWtFDcalUm3b"
    "mbbaLzYydZwYLoqVHy+PUaHEmyLAkc1wTdiSjbY1UOYKAxYbiccEVZRVPHbgAJCuIcXNQchFXRnblfxeL66+0QgudZwcA1+930AN"
    "ufPOzCTzWGqIY5YnMpum1PbkWgOe/nIazBGT+bvXVJJZAJqwjFwavsdM0Yjq4vYQyBXAs1/5D/XRMAElY998xe1/vWNAYPjwQicp"
    "JAcnhKhW4mPj3WtCJoEqfmh/7Ud/uwCEyQB5EbDCcqGqyysJPL5f+8G1STMJgfgDSGZY4hUga1NxxylSRJ2ioGaJ7ZslmSQi3vAj"
    "m6lfEAwc9tqyRzYO4V5DRaog8PgyS5iYI0V+woxRENoOQ2pZDUcVpCoewXir2jdLCkaWZhE/Mym+HW2YQ0uJipVCbC7Q2raxpuGE"
    "I4WTyazMMiGqIeEVUK7hik0KbVuTRYUyolg0TGQSPkfl/3C0iYgh4RpTXuPBVo8KqxrqXCIxoQ3aaKNyB4McR4VBiAbzsZ3NgEa2"
    "bQtL910qZpjQBFIBQOYQBh5DhKRXhgegCq8mYFVrxepdX4pRJpSQVhslIFOdJYXZcUwD4B4RkiZs29Yatzybd5ExTOjt6H4zGKr+"
    "5p9+fiOLx6kHzKYNiArP73AcXKrMzqKPITCp/fwHGAGzObPf+N03ffa2ywtSAiASGtkAGM1Y41yW7o8Wg7uhiZUf+zc1Q8VsHuKb"
    "n/2zD8j5Sx1XGAPG8Oz4vBsCjInt217wtz2yorlez8QVj3zgbz4dTt3bTjw4bvxof9H74IhX7nz0vlf8+iOolq0DMQMAu/KBf9p+"
    "wXvvwridPzic90khXslFtRU6m6uVvDE8PCL6bf/BrzxLbkq8wZ3ff6L5UBITPziVxe1kOHtDrwiOFT0jGK/tX/916ttQxMR3Ys6J"
    "X1/iMK+PiNAaE/8MGCsJAlnOvvIH99T1xRqbfICRTi3dbA5mb+os2HTpMsbpo/9ztdW50xgnQ5qDmMys+UFe54HHOqfnuuDNkOA6"
    "h5/6VOdM10UYuyMhTnqcX+Zxb249gvXSuwvj84sf6J1f9I4Zu6TASBxJZ543Qh7awMvFyjxxEfmVDz+6tZZqQsOuGc2I8jrm5voe"
    "aidi48WistUf/cvVhe1WlqgYu6cZ7qEFb3htwy/Ns8cGLnki8Yq4hn3nQ1fn86LPwthRQ9b4cDK8Zvb1HmI9sXyR+9vXP/rQ4kan"
    "j4yZdhUghPf7f/3jvdhQ/Z0lXpEVFl/65P7cRquRhoyd1iR5mR897MLWUdLbcW8d/de/Y2mjneSBZuy+imHRlmC9c0sXRur09ic+"
    "/ehkLtc0OFLsxO7ubMq7y9GZPbj1iYeHJyeLJAkkcYLWJpSn4iYGkYATyvHDW7cevpidnrYLd0Kc2Bk+uHf6L23WsQzn+Nn9e48P"
    "juaztl0MKUSc4EO7uXX+/LnTc3NN6TMOpTXGvtzNXjzcf3h0ena+OFukMhSJ3d5L2pxptzqd5ZWFjcVG2kw4jLHSjg72d188OXl+"
    "cDY/P2tT16eUJCF2fAeGJPFp4tNms9GcXWjPdGYQ1Sxl36IMXbeze+36YXef7awsctem3A9RCPFySFLEqffBB5+qz3P3re/ef713"
    "cQHY8Z8/7zLB5VmatXw/MPgwKOSIl0tC4Jyjdy549/jObq/buQDj/vNIk0aVqgLJyBUgXk4JQmESXXHQtYL3Aj71Grk1QiLQiQDx"
    "Esyy2+uBdyT4rTfHdDIxEhHTtMDYKJZXOElv0N6UiGm7BE2teS6/wCyVaJjCxVvwl1bPeG8CTmNWJMnR5UszWUIzTOPOxeTotjsT"
    "lyoxnZfOH87fzlw5pTmYV3f+EMSUFsmy3Gv01GNKJyXiG1cBgtOaahYszZN4SQOdClF4eacQFkIvbyBA/P+eVlA4IBYiAABwiACd"
    "ASoAAQABPmEqkUWkIqGWOaXsQAYEsjdwYFYzIqu/03Tdb49F5vlofzH9z/Z/945JKx/Nd6F84v+69V/6j/9HuIfr355frR8x/7Rf"
    "t37vv/W9ZH9w9QD+yf8nrXvQM8u72VP63/1P3O+BL9nf//7AHoAcC7+LPvA+Lfvv+D/J7xOfbf5r81M5F+Jf3/n94K/OjUU/Jf6B"
    "/qOELAF+k/3H/jeIlrl5AX62/8ryn/FI9S9gX+d/3f/qf4T3ZP7//y/6/8sPdb+d/6D9pPgL/mn9c/6H+K9rf2aehz+s3/dR77eK"
    "xNYxf7qQ93dF9Aam4+3isWwPH9SHvvRRYPDf9a4VB3xOgwbinGPzP7aUQnGPAJrjc2FfoYzjU3H2yX/lqVZ7bL1GAsMBuUa6WS4o"
    "TbKBlfmrF99q25EGZuZscXFL7wunvIyVGi3IS9ttE3cdVWWMNmPE2juqWMYwD8dtcW8DYL9eNRU9pYTqhWWdHzpjZcY30djG/Pwb"
    "4a/0m75z5XVvf/9hhQqM0iDUgYlCFWPv9haiMasdZBSeoobzYgCUtSvIpnC6GYPGZUiDjnFXBTqllJGPa4icpYXeJbEugkdpaFNu"
    "umJx0ZMYBXoOY85vW+ZQIEpMNJ1AZJfG/VRwkqL6L/gSEktlsg47zayo/9irgWk2Ay0f9wdDBaM7xSI14zoM//mNL//3YD2T3Avq"
    "JNDv0O3UlIpCFpToqa7cZaf2Mt2CDt4j/N3MKWiNTJNE8K/wXuzhBqBj6oNJXbkmsq393cIVAwboHG+Y6UdJ0PXUMi1B/OtOPZp4"
    "J7Q4sB9SVVzQMo5AYNdB6CAc6gxI+M9yERygmVvSq0mAZgeiRKPSJ+6x7LvgZPHzyuJGV233o6xWxcTaRuSGabnFYfTboy3lsMSs"
    "WZXEpifa/TsYyMWfY9Q4/xa5v0dbvwJBH/DPJqt6L3ZJ+d/ZEFRDZkdCPiK9+/tAEd7SQaUcGOZYowpke4IcbI5ItZTokmazq3wm"
    "UI7gUSKbIP14JzI7igb92nyI/VRwp/ue8+7R4NMyXjUBzSI/ymBOMcHGMYClHB1Bggch2ubcsyIbRwVE6M9XQalF4HDZk/zva+Tg"
    "HOzPKCRDgFIvs1PirpS28hb8AYn7JAdyJbIrA7lSKaTD9pCNJmcp5AKgZLXNA81NgrGjcX8qpoVoiiYyu6s1UlcIL/8x53zpuT4H"
    "2+gz6y+xCKBqcBy20VuMnfsvuGhqhmq3T+dAhBr+PVqBqeuOjyQdv/qmQbFSMNpoIHQZ3G2MulymXqyXV/55MjKUvJAjX47l+LEO"
    "TtP7jOl0tsg5BCBZxRsrLQ0BSknoN+4YwBvyOLe31gkWCpOS5dWj/Fnr967JVeFn39ggWnHADNPWXbgIoxL8V9gwPnvO7ogg81yW"
    "vsl0y2ADEHQJ2pOP/e1TkPe8/ZvBli/Pf/qbjh6EkQr1RoidpKZ1e5QKHrU1oAD+4X+GX0fPfiWHmflUjDt6Woqn2W44//Ps960r"
    "5Sp/oRKUJay6drqhl+jv5osSHw1dMTHXF6lcqJQ8n8Hf3hkonSEg09cbOnamBWRK+BJD1c3/gNe5uaLoJVyg9T+LPQfOgBdBnYXs"
    "AXNCi7+xrrab71q1Hrqd10tNE49/Jmz4qRtypvoT0NAAAh+eFbH2ogdoO2FWAKQUU7/hGJK6WHQ+VRl6ZSKn2/pwmwQiVbQjuotp"
    "y/ie5rgREvDTBHnFv6c/qO9C6c66P4MDbOh/BS21Kt6l2MpTfaipk7FkPBL1kX7QLJCxV1a5/6BZpjVJT/rKk0UuZ490FJ7bHLo6"
    "7XNoZBH/Mf8Y5KY49XCKmvckUng7TOA/5Prr3dshh7P883Ttm/+ET65KrGdlXQJSklfopPvfgD6qALrdeWr4xhUFB2Z65v8O6Ojw"
    "FG51/6oONF8zrHeF9EEA1wsiNjanXlC0htHlFE1KZeG4FXpL7MZW19Wy7CUtNaGa21K1u+EqWoTIFmhUumzutfQWhXVOM3HMMMvo"
    "yhtFdvVnvVMPbV+VbfkhIpmJrenP1EYxNAvhjbrgYbpWKC5S59z0eHIyjU87mHqULAnaexOSqqW+QwELJwueb9MY5QWYE9f/vx5z"
    "4+Xh6RMdAlcPRefOoHlzypZCoBs/XGHIW08WT2hCGHzXTfW239S2OhrXd+7BObXXJHuVbjgdK3q2Z51dlWmP1KSLHgqbYuhTnmww"
    "PZ105Q1VYFJ3MathCVGLBX7Xz4Hz8YsjSJr3bCwXJyghaWU9q13dcryWoVlbFbXqpZEZ92ltaAkVT0KfxYIvAFtLe79hm9vT6INv"
    "XYv7+83uxf2+top6YuPO+PP87cEFntw2voadq3IhO9VTONdUsjxF//y7Qoq60OOylJl08XuTBSqeambFfTorEkI+mOgf+ge0rq8B"
    "hLqif/1sXScAvXwJ8puN3FqtImohnWaYD9lsWyloKUUqkhkIudP86+SsLSUInwm7SzfEd519c1kLYHzhtt2qdjLMdfsrntW4bQD2"
    "1i52i8MbceFgMIHJPGeZ58XnApjKpYm9tTculWiYUh6MdWILMa0M0amhUeHIJiJRZKOk4X/PGLkazMprzkODZKuWQFBG2o6SEs1f"
    "tIs20Qx83/GFBt+nC3LlRdjOzI3mL4iBdoU3CnXgrkRsum5vOMjBHaz+vNNiRIEhaHL8lZit2pmaYs/n1udcrVUjE0oOO+h1bzZn"
    "WoWAOf/woOWKBPVPLfX8BQpuBQ9gxDAbQ2/vWQ/8cXX8XeRZNGwTiy6gpcV/3k/QN2rX6ub/Bhhr+Y0WGvXONTOCn51lBZVQ1Uoi"
    "J62FCfXlwLi7HZ3dJXBexYzVgeFE0hF7vztoT2jj2iyNAyBvrlEa64+C8UK/stY4kePb16DeRi35QnG5yV39C5jkTU9/EDbSsf6A"
    "TE8vCMIJwCMFhkuuky1kJxNnvAb4JM9hT8dzbRKrgLDmNvziINhaGEkBhy6soyLUoGzkIi/OYcDA3HbFhKMnDV/voaxbWaMQGx70"
    "GP9EO4PFBnqptCu2qQ1tJCRsiez496czkhSIhFr3poS9h8zxOKhuWNCz8iZ1TwA7sLw0ObSilm6VaeJDf2vY0QaHLJ1Qf4GeP+sJ"
    "lozaQP/go/15Sfw1t1PgJ3w6ozrYix5kvXbTLmP3O5nqidtJ9RAk1nU2lwUrYWNr6l93Hp0E/cYjLy0fazujeRs1OuU+uQwhN//l"
    "XPIBVkcqebq1vHskMzMegXqFGQCp6WIfR6DS/KqoYZW10U4tn8xnjqk4KSkc6mvzV4zeKylcZv+9eJaB6no8ZnS4/DTT64IYrTAQ"
    "9Q+2Ru36+PMw0NLs50qhJNXg9jdlxmVGuaZgIP9Axgey1dHb5udKfbknDN1tBmB+N49cZLGe+1H+qSEIY0OH5n8jRfz+UnOjZbCX"
    "D2hZqBL9JxJIfGOQ6HSKWJ/meVal4PCudEVlDjaJz7P99jAp/uf8qU/t1LEeCo2QSunSkZzB4fghMIpeyH7uXVZ5nz4TDuezq/32"
    "6YRanRxkFrgOy5u7Nr93LYlsF6ofm+9VpxOFl0FQxXFopW2A6bphuQfff5kyoGZ6YlRuCLhN6l4zu5bvUg1lx8NQtsErTDCrtu/V"
    "B23TOiJU8S9JTOs+tXVxFngQrdb0Mcy/Smw+S+QdRHmmuefLCaSp2fqABL+g6hPt2uPfEeXguG/ZKSoupC/k2DBaUKH16HlI7IpD"
    "5kQtGj5na6Dlj/8gwyAeQKSuum683L1CtDBgsrYMUT8C+y71+2qE0uJXdILNT/2s52pfVVLUu+2UKg7PXnd9iAIJRfFn0ELcBhXm"
    "6vOb9YC5+s6jFlSM+G1qSjM0jICj3TCaq2fOMGpI8OqXEnv+kjoaREVfxYUfkiUbsNg7MUFbTtmhaNKzozuPq8GmuD4LtHrGhl1O"
    "0O5zJAiS06JwG2g1KUuZXJ2hW2RS4PEXSRWsw3EMsaWNvyMXHP923F1DFhkFzFTx2bEktpNf72mWEO/pgGHP2/w9qbM3bZpEyDkm"
    "os09P0kEx9y/csYNa8qttMYwK69xE4jeY7ZPYv+d7MWl1+31pVYbwJFn83qbkbtBZDkZtrKq9kp82WAo+SxQhxPx/fmu00Nnra2d"
    "kPtYWPNT9FiD81aYGMvspAfhIxci+B8v4FyQAET6SZC1Fk9TFmmakLrS1nBMeRVARvnFaxGgxdFibaHta0CAMFYLXpfAY91QHSwo"
    "K8cNfM3+44iVLv+AEC6VCK6rW64ZgexRf1Fx9voFNyYlHxncAbmSw1ciHDZGEikSH6b7kpyqhnlIF+2WuL7lIxzyIndIK28T+98z"
    "Xg7rKGsNhR9BwNt0dap/cSs/ocowGFBOif2UnFfkydPo7ZTtFgmyXzCbTO8wouR8SyJp0JqcWq5vh5rUhgjmyuJg7hlRN4XhiwXj"
    "85OSkDh9xBf2RCC5sNWYfhBX5vYh1gHtivXX8WkFbsS3mSBW1+5n/6PbvIEhkiG91bdYrhzGFc/H+V0ITZn50nVEjvE6f5FSzLHV"
    "8y4B0pTqcP6Xi8TJyYJ3Ffa7/Eba/oqCXmAz/6JUD45PRKoXivCpb/ZRg9EccN0qCkevV3ig9SQU2uT/Qr6Ce/m5sTpOkX2vdXv7"
    "vdD5J9f/2kODiM3P/w7hsoE4EXcJZQZpi/ppC1OF3+xitG9MrJA7P7pNl5KvIf3yLXEcsd5tr+/9jTz1ZcHCCRlzaXbhZNsdXXhx"
    "1r/+gKfJOJmkcaNkjz1W9Qbb0KT4sn/XxMfCl+SvNO4lT16j823h5WTscuND+jCP6UboVFDPraB5d0psc4vmRSBCdieFghh13VFf"
    "bmbs2qqp2ZJ5hxgPt5qf9Ian7n5/+DaVzD+eElNuBW+zenetTum523RhdqgLaa/bUewchTjQs9D7tAij4FpZS/kJgAkR9YMnKaPd"
    "hiMPaO55x/kO6rkiMnNYIGnUK6x5Rn37UOHmDYvPz050mgdaZdiSjxfqsvx94zsc4WTom/Wkx0V4dUcs++iM/gZuS93vBlQ3Iqam"
    "yRCPbuv+dAYXFHlFApd54g8bBY7CFRdY2u2Fkb/UPq6SB4L0bVz3AfXpo2WVlfy9leDJ11xKnWMDbs47PusMzyAxWpCU8Ej7Xp1J"
    "jDshXNBMx3xVg+LWzWwOH7gz1hgHGbmDzHXMzpyQPfzBwJMbFGNaF7WtJQeu2COGn/p5dmDstqj7+7sQaNgV3muQsiiXrSn0he/a"
    "Tgf38L8oPKV/01F71fJ8tFNwIDlX4VOsteSKYLnWcSaPMteUC31XTvbq34H6mQ6r8tP0J2saDB9A9dTRRM7Q6xLaW5riS6zgvi3h"
    "C4+GP5ewhodsloEXPy0AcyptQyaXwt/TnUcQud3hzKrqxzQM0haZ8tHHnqmjWne1rK5Tc8cxDpKDgGzlHgZm1zgm84EnHuTBW8Su"
    "mRHNa+G83kdoz0FcNmDemFSk7NlYt5aWGVpt69TkrqK2LCiCFeFgEqeeOJasHclS9ixhn3cy5ZLahKb2eZEQ9sMz+v6p8td1Gn2b"
    "6eUh5i52LzfMJqByosKdhqik9DqJnq9utkZq9tPtNo5NMRWqTFSUdfLVUXEvsqe5r6N8yWqDmC/PnkwhMefouiGlMiLCTlfPmifk"
    "6UnuyseKgnS6nIzKmqyCINhSTk+PF+YQ4hOqc4l72XqrrUexW4H4LdXj0o9InL2+YqEIzjZwZP5SgwETmktASbpue6+TVlvAxoI/"
    "GdTv9W/w3OXAtn/mcyCgyhzFLlDZriGgE7e7Sn/B4+RF2BN24m6COeTYCo2m9KcqJzW6YCxjWOlg+keEqnwoqRpwZjv5o/CfLR7B"
    "YxrbfOL6rAp/yecZ89a3jPW4Sq+1+y0dYap17jxYgtX+T9+oXf/UzzaMIaeMY7VEinXKXJ3x4r12GRtMa1txWKwnuzMLpfFEQaAn"
    "X7Qj215nPhhawDeDrxyIYjVjRDKya4v7F0s+aLLnr8tPrH0V/J/CCmGFUoAvRPAI2alfrY3cUwk5wPtMRfVz0USUDqcjB1RDtySb"
    "kBv/HM5ppEfxXMUFUOikXl4hY4athHIlmTMwNQEVBUERpQSw5+vRRAfoAAt/zBuXgGRSsu7zaOTGFpoCQma19LowpLK8VV9wmGpK"
    "d4l57E7++wzkCABDLmYH0x6BU7Da7O83//tUJVkkxKhb+kne6I4S3Mjbvmq9CYJ6cqjwbu8gvf/1CnR75jcrnqAge/nhK0KS6Rbc"
    "P34XLqZasYu6cwCLUOeOuw8iYZGw/TENc8rTmYc0jbp8rgUdAw4g5V9RF1Y5x+D0pvrG1HVdToxkPCFBwvG1X6Q3ooSDUkhQI9PE"
    "sPMlDoN23p3XtAKHEdGs0An2H0nDP/fWt2HKrb7xmrgFRuEf74nT56d8+txNbGk77wGW2rsHH765DfMfUpi3iFQoZlhZLk9CaQeV"
    "MaBAUXhs29tQaVy1l92hRvQOwBAZYyxnpRIpCXDItiFC9+lPtLRt/wr0ppn5nIDHlGPXgqlyrNz4YqVMxRRq17Bo60NlCa68jD5h"
    "qHoNOctrvBOCls47cKv1YXx2U4G2N/1n5KjastfYhL8f5FM9qumul1JjGdgC+Sh/bZk8qUMvDGj4QtEBK5CO4I9y19OHYa7jwI+L"
    "v9W4Hg1HmnWNY/lRG1omtdCXL5ZaROdrhKZzZ+IhZZeHZhho0sj7Xb/InQHFPQjxaNFXPoKr/XlPs98djHHBWhN19A8aKGNAwJdd"
    "cbhsTnKTA9h7whCLuE/X4VeUZx2Wi99uB09P13s05+Be+w/Wc2NLLM7Od8KxNARzO0kRe1dYRRo6YXdlISz6gckCRnEhOyF1dDJc"
    "1SZqnlbw54PZNENC1j0SVgeSKZJ5O9b/o1sMLVWGePZqUPGK6nAsDf8JsH9/aaPTiZ9DjRIIsJDBinG1jXUg0t+s9lpaBqvaWMWE"
    "SELGp8h+9gAQ1deLgnICLHfA7UYLjHmQKu2TvYRDk4OObd/1LCi97J+tEsbwGdPSoJ8kXjyBAgPt+jsvggUiw+eBqmW4f+jOtUgE"
    "arVNHABWdwb4cxnb/lHlcc9iuTyH1HZatWH54hQe89bZ9gevLcEsJvK4yXoA3eP1rBsqS+uBAhOxjFkeny0yn4ZggeRGv2N8jDJY"
    "DmcTyTGglJU/Z/wPy4IjUqjRLMmFRdXa1E4RBRRo+NfWw1vqozjh4Sh7TPHV/4lsmPh4nFFZLX/UBOmv/rrgP4iukfgoRGvrdfPT"
    "7/xTJHqEvAx5vDHPejp7Of4cfwzjOcaIbesnXl7P7JOLKMdF+c4KDKGBYEo17jGS4WhSx+mlqmS2O0w/XT+/WWHmvsy16zLLETkH"
    "TSF4IUvfxROVTf07OXoFbByIA5YQ7vj1vO/bwPSbDWpUkvbA4QiGq9jAKMYI4oRMfSfSSEXQ5hcQpYfZj8Z5dfYOMpmxZOIvdQVl"
    "wbKPPrieEVQnLNBDaNr/KcMZhCULeyg8ydf6PHnVUNGqCCLqdlMmVSThRtSVBNNxAqSRraNHr/iefVBjRPWqckYKd2hYQF8KGHgT"
    "gXq3kgwLzOl21g32pdqlblES971jKZIV3DlG0tAjVE4SoIQWNqKD+SIq/FHvBicMu+A+zqmNKF4H0YDotr3HflYVXykWEwgtN4He"
    "OIKpHS9TZI5hed+rMhXLESud1RMLdXB4Vvusm7a2vM8m40Dy8nOoqXF/6N808Khlk/hkCN58vIVEBx3DHKhUrbZdmT9zWQwXlPh7"
    "r/El0AovUBQs0jO9BF57k/Ogmt5TTA6FJ2bxBYfdji5ED330S4cwj7IDGlEh17hQ8KOHn1skx8sYcDyNKKy4uEebHkgURFJubAqH"
    "kmWoB6AReP47TfdBnYX4av2Xb/deZwguC7YmeJKP8W1I/10rl6NdPJKlPKYO6Td5DPkovoP3SHzeFZ8s+ZahDl0VsGjgLG99K3Cp"
    "JRfyGw+cbEK7lhowEV1XIayD94KgFFY5U//h8htEFbB/1c+DodDPgIAascDTtGMKTGS2G25PiQ+uktEP4Nw6TEroHRmTnmYxxktD"
    "mf287Y5AzhPHxs38UtaQyx1WJc9XsPpRpl4UfzPVjxC998HyZtk3FxglGnW2DzZS8foAGutgIe5x9Ca3blz13xGNjPd7JAlUdT9I"
    "UUCwy5b8WtdCozsylHwFWWK8BJ03uUa+RtJn9R6k6aLPHapflgG8dpcAQJOhhrewqq2Op2sCp6ZuLy4ndRNNi1g9rSbuiyqfAI3Q"
    "nW7uFJN2zHzf/BRkCNiPYFrsyHQdKTTk1gL8Zw2bmw9fGobAxS9E/Of344tpp+csooUpaMPrxoywh/YxHwVVnDSMllyLGv5IC87r"
    "EsgbE6Ds2xRHSX1qBvZRu8yS1QP+P6VWHrrOQ3CVIbDa1LwkZUecitRoQI+CH6miWvGMH12cotn550uHzWIMT9hqUXZT4vnwbTpF"
    "8VRDlb37IWx/bFiJR8R27jygeknqzhV8RGNzF7EoozUQgX0hc0UTolaeYbGqDkZwDX5DFA02jEQ3bQ/p+9h3Ib+5Swu6fn3EtzwH"
    "ZcSmgxBpwGTB2oBSJvEUB+Yonrd6YuL5QKY0+mFS9BCgkw2uZ7OJElohCyqZy8ot7jzvkQgSZ89GUhY4MK5TDC7nD0nw/imsbwaQ"
    "7zh5ZnlYd13BOi2WN7cTTRaK7QlCPX7FOcDVjHVm5xcAyRney1ZUyuAOtuTqAF1iWPIExrXsOuDPKHnjBqpV3xqVGV/vrXJxwfU5"
    "/qZ2MAFBbzVtexW9gF6NHvTa7OD6EaMxsMIDEQDXHSv3xrgQF7tjNV+L87nBdpHPRnxUFC5e+M6xmWU+5hbHRl6OTNdoNZ/wwzZY"
    "jb7P3EK8NaSpjooCkNvhTT1szbYX3MMaDdCuxeRSEq22L0rhhe/rYWpMYtokGkooUd7eA3MAg+n4TDPso1Dq403WvsFvhPDDvzsY"
    "BYkeQtw3m2LzJdmhvDJZDgitx3ayYbYiQrw+n4nP9c68vSQHntjIn2hHdg5e0Jsrp8MFXiFaolSXm6b1LxaIZjcCr6CIwS/VuNol"
    "YWDgDudJe49ih11+eDHKszvlhBH939Pp7GdYchbsxb8Ee5Lhu88vIpzf+/uosbx5O6bAcfs1+QVg2RDqUr11Xv4iMKMQSJ2V8ubR"
    "OeEQpJd38YgTioI/2bIsViDytsFTbonLT+Cexxg9GBRJxlXRxGmZ7HjlYST7duMwSKvgpHH2+KmOH4z9RxrpZoKOH5uUfHeE3jy5"
    "x66PgT0wE2h3PYmQwgIJUmF7k26bIF6lYJ8HkWpEeNocvXoVZydDFvauE/TxGLHN0WPPMVMreWzK3w0RAOWyxMoGxOkJKvmodj9/"
    "U3WhecQFYVgmoW4fsMgosTCPp8jYke5chEAWdI3y9JuylUxrdXHexA38sk7GB+kW5P7SZD7HxitvZdSh4QMOs7nPxTXnwQTEEgSz"
    "1nj4smJqImgTMeqzVACoRNAXcX0WahBie04QznZnXXgQqjueW3frDavKtf8UC1xSyHk9rz37SJ4Xul5DE+DX7ohn8tlttYFoshz8"
    "6HOa11KsomELq/gcSX6Wk70NyHVtSzWpXqXIFw4EKqNVbDDSe7x11UC4hMptcgKCgYnlxqc/a3lrhwIALolL5oaRBln2nZY9xObk"
    "X4Jl+ctzXTKTZS4TWmaU9qJNyWZLBBCCiivtNipnEN3pcToBXvvOFltDLWJeMgaEHB79WqVqv4vJxESmqiX2Wx73QTe1l8oLJjU9"
    "CjZL7LNECBjPpBZu61a9jWnNiAnGmJ3hnHamC1poUJhGQWuyrtwWd/0Ln15al5AskOl7u8efs0u4J630xi5BOamOJAV2u1vy947G"
    "PQhJXSe4Mx7YiHY9UnKU3BMyMXZKgESUDMm6QS9W0ar8q51hVZ9qF5yvbs1f3BNxeCi06H69nQvvmUlx+G41JzO0/kKp2oo7bCSv"
    "+qv4Emj2jrh64X9CsJpicpxJbV04T4Aa61iUQettiRWAYQZozI0d3tRMvIf66tufnnobdpFBICokfJRsyQdUsWrqovOpegnlRFJa"
    "oMBi2TY7T73mn1vyXHhb78EFgMgv6Uza3cF+2zbsyMbNir8fhg+tdaALfzA+3AVr33r8uNBWGdNfqqr2KW2A++/MY8mXVLpdmPF/"
    "TjtZQQMd6GYiEcQRImL+fL5jmXnd0VxRdgg38Yp83bift9KdK1MrU58kdggG8XLTZtdmjI0qeBHp1qhCkBlvvEgbjRBAO0EAcaPF"
    "IF14awqOnxadSl1BaxgnaAq7hvxXWGTXig703rFmU9sw8bryuDCtsUwfuJ5xA6OZqRZ/dPsaPcK13ls7X95/o+Yzje1Fmfti3y0r"
    "vLI6bghAPkrQ+voMxr1Ta+LszxwRWH7xXnr0k3YzAtKMObj9i7J1TGdXlHuD5t39SQNnY8S27YbFu5QRbVzeG0JZpxvpr29Txjtc"
    "0e42aBK9Bsra0Mc0b3GBpBOapOxTmnuGUK1gASPGQadPF8NQOM6sSngLoK5ZSVCJVEOM+Bk169M2ojJlgOyZZAllEgL5IRgKbeZZ"
    "SPkI0pt/OcEL80An4d9ntOc7woJ4PYWaKFrsdTq9AJdrtT6q5dlBhwulX00zA42iP7jWYUgUNgSVr47oln3mOyrSaEj17w35dJqi"
    "DARyzbMump5V0ypkgKM3Bve4406YehYNtDpbd+FyQiu9M9uS26z7VULFaWrHoLao7kUyKzxUJlqOrsohUeP1UmzVbXjV1Qsp3Xbv"
    "/wIFjpQPweNh1RTXtPydy7bu+0qCtzHSGFfEhQdEeGUAx72Y0mmYln30DG3oiuCPyWPX9LIHFA4ZDamCg2W4gH8JrIGR0Pw/lR5d"
    "I+spyZdIFnPASdewnRNWYmFAABNzuh7JBK2PfBk2DUwCgP4KEduOM7YS3FZwdKIRFQBeCx608hTRX3k35+1nLPur9o0+0DtWn0jm"
    "NZqrViCK6nTJtf8x74I3+u9pSf34dRmidi9OQVbEpPty1HHz3DRsnz6nK62XrBq/7GzXB1Snmj5jI0mt7rWr8Y3FsRkOKRsneuuY"
    "uvB1PzNRIrWIiaiO9yo4ZKNzMV4jIvVtzqjtFAcUiSvwWbnjP+F7sARdPi+4x7oR6hZjm89dMq+onz3UTXK1a3Zii/s+4Qy4tbmE"
    "jrVS55L0zV8cMapX1T5IcVR2c0/EFgaXY42VMmMTVs+XWWh7YqLGEveXdZXKY26gqCvO+LQ9HRqSTjYUMbCoudmEj1sikp1fUWFc"
    "t7BW2H+1Wf5a0IbG6n4f/x91mQAj8s4srzaB3RR/cgqHnC/F1U36RKTTaxDQ87wKelr5432NPB8sjycuA+MKKQE3HAjVJyEcsmQH"
    "fXodAI4+YoKI370ymCTDvdk2hpu812Zpfx1SlCdAkWM9SXA0JJw+hH8xSmVbBRBn0m8+zFF4P7O9U3WU+BOKXVHfTVdUjRxTgK4b"
    "HD8a9hb8+n+SyHODLfeAAABJrZ7D38BxWZvyorpZsf4AuFeoYf5/+FJ+6B8ytSwYQGh/XwLhLpQK1uqmymKlTE9AxAvAa8lfhtQ3"
    "nOX92uOvxSyUpr87dYRCR1RWvgiKrgZG/Wa1g++j4g/nNMfwM+ggYOSgGPjPTsLBIpuHfHKydfH8HddDNEe8JjYIxSyS7PcneG8W"
    "uzRyOrk5vu07xzqK20MwBagAAAAAAA=="
)

POWERUPS = {
    "double_profit": {
        "name": "Double Profit",
        "description": "Doubles your next winning hand's profit.",
        "price": 2500,
        "vip_only": False,
    },
    "lucky_save": {
        "name": "Lucky Save",
        "description": "Saves you from one bust.",
        "price": 3000,
        "vip_only": False,
    },
    "dealer_freeze": {
        "name": "Dealer Freeze",
        "description": "The dealer cannot draw cards this hand.",
        "price": 4000,
        "vip_only": False,
    },
    "extra_card": {
        "name": "Extra Card",
        "description": "Gives you one extra card if it does not bust you.",
        "price": 3500,
        "vip_only": False,
    },
    "royal_double": {
        "name": "Royal Double",
        "description": "Triples your profit on your next winning hand.",
        "price": 8000,
        "vip_only": True,
    },
    "royal_freeze": {
        "name": "Royal Freeze",
        "description": "Stops the dealer from drawing for one hand.",
        "price": 7000,
        "vip_only": True,
    },
    "royal_rescue": {
        "name": "Royal Rescue",
        "description": "Saves one bust and keeps your hand in play.",
        "price": 9000,
        "vip_only": True,
    },
}

# =====================================================
# 🎟️ PROMO CODES — EDIT THESE!
# =====================================================
# Add or remove promo codes here. Players enter them on the dashboard.
# Each code can be redeemed ONCE per account. Codes are not case-sensitive
# ("launchday" works too).
#
# Copy a block to add a new code, or delete a block to remove one.
# Every reward field is optional — set it to 0 / {} for none:
#   "money":         casino cash added to their balance
#   "vbucks":        a V-Bucks CARD of this amount (e.g. 1000)
#   "pirate_tokens": Pirate Tokens added (worth $50,000 each)
#   "free_lootboxes": free lootbox spins added
#   "powerups":      {"powerup_id": count} — ids: double_profit,
#                    lucky_save, dealer_freeze, extra_card, royal_double,
#                    royal_freeze, royal_rescue
#   "description":   shown to the player when they redeem it
#
# Example (delete the # signs to use it):
#   "FREEBIE": {
#       "description": "Free stuff!",
#       "money": 5000,
#       "vbucks": 1000,
#       "pirate_tokens": 1,
#       "powerups": {"lucky_save": 2},
#   },
PROMO_CODES = {
    "LAUNCHDAY": {
        "description": "Launch day bonus — a free lootbox spin!",
        "money": 0,
        "vbucks": 0,
        "pirate_tokens": 0,
        "free_lootboxes": 1,
        "powerups": {},
    },
}

# =====================================================
# 🎁 LOOTBOX — EDIT THESE TOO!
# =====================================================
# One spin costs LOOTBOX_COST. Prizes are picked by weight
# (higher weight = more common). Types: "vbucks" (a V-Bucks card),
# "money",
# "powerup" (random power-up), "pirate_token".
LOOTBOX_COST = 5000000  # $5 million per spin
# =====================================================
# 🏆 COMMUNITY MILESTONE — EDIT THESE TOO!
# =====================================================
# When the whole community reaches this many wins, EVERY account
# gets a free lootbox spin. Launch weekend goal:
COMMUNITY_MILESTONE_WINS = 100
COMMUNITY_POOL_MAX_PER_PERSON = 10000000  # $10M per person
COMMUNITY_MILESTONE_REWARD = "a free lootbox spin for everyone"

LOOTBOX_PRIZES = [
    {"label": "1,000 V-Bucks Card", "type": "vbucks", "amount": 1000, "weight": 3},
    {"label": "5,000 V-Bucks Card", "type": "vbucks", "amount": 5000, "weight": 1.5},
    {"label": "13,000 V-Bucks Card", "type": "vbucks", "amount": 13000, "weight": 0.5},
    {"label": "Random power-up", "type": "powerup", "amount": 1, "weight": 95},
]

# =====================================================
# 💸 PAYOUTS — EDIT THESE!
# =====================================================
# Win a hand, win BIG: normal wins pay 2x your bet in profit
# (so a $50,000 bet wins $100,000 profit + your bet back).
# Blackjack pays 3x profit. VIP multipliers stack on top.
WIN_PROFIT_MULTIPLIER = 2
BLACKJACK_PROFIT_MULTIPLIER = 3
POT_HOUSE_BONUS = 0.5  # pot winner gets pot + 50% house bonus
GODLY_PRICE = 1000000000  # $1 billion
GODLY_PAYOUT_MULTIPLIER = 50000  # 50,000x payouts

# =====================================================
# 🎡 JACKPOT WHEEL — EDIT THESE!
# =====================================================
# Extremely rigged. The jackpot starts at $10M, grows every second
# (bots are spinning too), and every spin adds its cost to the pot.
# Normal win chance is tiny. Force Win = guaranteed jackpot.
WHEEL_SPIN_COST = 5000
JACKPOT_START = 10000000
JACKPOT_RESET = 0  # jackpot CLEARS to $0 when won, then climbs again
JACKPOT_GROWTH_PER_SECOND = 4728.6864
JACKPOT_WIN_CHANCE = 0.00001  # 0.001% — extremely rigged
BOT_JACKPOT_WIN_CHANCE = 0.000000001  # bots: 0.0000001% per spin
WHEEL_CONSOLATION = [0, 0, 0, 1000, 0, 2500, 0, 5000, 0, 0, 25000, 0]

# =====================================================
# 🏦 LOANS — EDIT THESE!
# =====================================================
# Loans are ONLY available when a player has no money (balance $0).
# They borrow LOAN_AMOUNT and owe it back plus LOAN_INTEREST.
LOAN_AMOUNT = 2500
LOAN_INTEREST = 0.10  # 10% — borrow $2,500, owe $2,750

# =====================================================
# 👥 PLAYERS — EDIT THESE!
# =====================================================
# Bots hang out online, play solo games in the background, and will
# join your table if you add them as a friend and invite them.
# They bet, play/fold, hit/stand, confirm Final Showdowns, and chat.
BOTS = [
    {"username": "BanditBob", "vip": True, "balance": 85000},
    {"username": "ChipStacker", "vip": False, "balance": 42000},
    {"username": "LuckyLarry", "vip": False, "balance": 18000},
    {"username": "QueenOfCards", "vip": True, "balance": 120000},
    {"username": "FoldMaster", "vip": False, "balance": 9000},
    {"username": "AllInAndy", "vip": True, "balance": 64000},
    {"username": "SilentShark", "vip": False, "balance": 31000},
    {"username": "PiratePete", "vip": False, "balance": 25000},
]
# Only around 10 background players total.
BOT_COUNT = 1250
_BOT_NAME_PARTS = [
    ("Ace", "High"), ("Card", "Shark"), ("Chip", "Chaser"),
    ("Dice", "Roller"), ("Flush", "Finder"), ("Gold", "Rush"),
    ("High", "Roller"), ("Jack", "Pot"), ("King", "Maker"),
    ("Lady", "Luck"), ("Moon", "Walker"), ("Night", "Owl"),
    ("Odds", "Maker"), ("Poker", "Face"), ("Quick", "Draw"),
    ("River", "Rat"), ("Slot", "Machine"), ("Stack", "Attack"),
    ("Table", "Titan"), ("Vegas", "Vince"), ("Wild", "Card"),
    ("Bluff", "Master"), ("Cash", "Cow"), ("Double", "Down"),
    ("Easy", "Money"), ("Fortune", "Fox"), ("Golden", "Boy"),
    ("Hot", "Streak"), ("Iron", "Mike"), ("Joker", "Wild"),
    ("Karma", "Kid"), ("Lucky", "Lou"), ("Money", "Mike"),
    ("Neon", "Nights"), ("One", "Eyed"), ("Pit", "Boss"),
    ("Quiet", "Storm"), ("Royal", "Flush"), ("Slick", "Rick"),
    ("Turbo", "Tim"), ("Ultra", "Violet"), ("Velvet", "Vic"),
    ("Whale", "Watcher"), ("Xtra", "Luck"), ("Young", "Gun"),
    ("Zero", "Cool"), ("Alpha", "Wolf"), ("Beta", "Fish"),
    ("Cosmic", "Carl"), ("Delta", "Dan"), ("Echo", "Echo"),
    ("Fancy", "Pants"), ("Grim", "Reaper"), ("Happy", "Gilmore"),
    ("Ice", "Cold"), ("Jolly", "Roger"),
]
for _i, (_first, _second) in enumerate(_BOT_NAME_PARTS):
    if len(BOTS) >= BOT_COUNT:
        break
    BOTS.append({
        "username": f"{_first}{_second}",
        "vip": _i % 9 == 0,
        "balance": 5000 + (_i * 3737) % 90000,
    })
# A much bigger crowd: 500+ players total.
_FIRST_NAMES = [
    "Alex", "Sam", "Jordan", "Taylor", "Casey", "Riley", "Jamie",
    "Morgan", "Avery", "Quinn", "Skyler", "Dakota", "Emerson", "Finley",
    "Harper", "Jesse", "Kai", "Logan", "Micah", "Noah", "Owen", "Parker",
    "Reese", "Rowan", "Sage", "Tatum", "Wren", "Zane", "Blake", "Cameron",
    "Devon", "Ellis", "Frankie", "Gray", "Hayden", "Indigo", "Jules",
    "Kendall", "Lane", "Marley", "Nico", "Oakley", "Peyton", "Remy",
    "Shiloh", "Tobin", "Vale", "Winter", "Yael", "Zephyr",
]
_TAGS = [
    "Plays", "Wins", "Bets", "Cards", "Chips", "Rolls", "Luck",
    "Stacks", "Deals", "Draws", "Folds", "Raises", "Bluffs", "Spins",
    "Hits", "Stands", "Doubles", "Splits", "Calls", "Shuffles",
]
_existing = {spec["username"] for spec in BOTS}
_i = 0
for _first in _FIRST_NAMES:
    for _tag in _TAGS:
        if len(BOTS) >= BOT_COUNT:
            break
        _name = f"{_first}{_tag}"
        if _name in _existing:
            continue
        _existing.add(_name)
        BOTS.append({
            "username": _name,
            "vip": _i % 11 == 0,
            "balance": 3000 + (_i * 2917) % 120000,
        })
        _i += 1
        if len(BOTS) >= BOT_COUNT:
            break
    if len(BOTS) >= BOT_COUNT:
        break
_suffix = 2
while len(BOTS) < BOT_COUNT:
    for _first in _FIRST_NAMES:
        _name = f"{_first}{_suffix}"
        if _name in _existing:
            continue
        _existing.add(_name)
        BOTS.append({"username": _name, "vip": _suffix % 11 == 0,
                     "balance": 3000 + (_suffix * 2917) % 120000})
        if len(BOTS) >= BOT_COUNT:
            break
    _suffix += 1
# Players message JamesWW2 if they see "account locked" / need a reset.
BOT_PASSWORD_RESET_MESSAGES = [
    "hey JamesWW2, it says account locked 😭 can you reset my password pls",
    "JamesWW2 help, my account says account locked, password reset?",
    "yo JamesWW2, I tried to log in and it says account locked. "
    "can you reset my password?",
    "JamesWW2!! account locked 😭 pls reset my password, "
    "I need to get back in, I'm on a streak",
    "it says account locked when I log in. JamesWW2 can you fix it pls 🙏",
    "hey, account locked here. messaging you like you said JamesWW2, "
    "password reset pls",
    "JamesWW2, it says password locked when I try to log in 😭 reset pls",
    "password locked?? I didn't even do anything. JamesWW2 help pls",
    "my password is locked, can't get in. reset it pls JamesWW2",
]
BOT_CHAT_LINES = [
    "gl hf everyone 🍀", "nice hand!", "I feel a win coming…",
    "don't fold now 😏", "that was brutal lol", "gg",
    "one more round?", "the dealer is scared of me",
    "🏴‍☠️ pirate token pls", "my streak is alive 🔥",
]

# =====================================================
# 🖤 PROFILE PICTURES — EDIT THESE!
# =====================================================
# Emoji pfps. Band album-art pfps are added automatically from
# MUSIC_TRACKS below (Tool, Metallica, Sabbath, etc).
AVATAR_PRESETS = [
    {"id": "emo-heart", "label": "Emo Heart", "emoji": "🖤",
     "bg": "linear-gradient(135deg,#1a1a2e,#4a0e2e)"},
    {"id": "goth-bat", "label": "Goth Bat", "emoji": "🦇",
     "bg": "linear-gradient(135deg,#0d0d0d,#2d1b4e)"},
    {"id": "skull", "label": "Skull", "emoji": "💀",
     "bg": "linear-gradient(135deg,#111,#3a3a3a)"},
    {"id": "moon", "label": "Dark Moon", "emoji": "🌙",
     "bg": "linear-gradient(135deg,#0b1026,#1f2a5a)"},
    {"id": "rose", "label": "Black Rose", "emoji": "🥀",
     "bg": "linear-gradient(135deg,#1a0505,#5a0e14)"},
    {"id": "chains", "label": "Chains", "emoji": "⛓️",
     "bg": "linear-gradient(135deg,#151515,#444)"},
    {"id": "spiderweb", "label": "Spiderweb", "emoji": "🕸️",
     "bg": "linear-gradient(135deg,#0a0a12,#26263a)"},
    {"id": "vampire", "label": "Vampire", "emoji": "🧛",
     "bg": "linear-gradient(135deg,#12060f,#4a0e2e)"},
    {"id": "ghost", "label": "Ghost", "emoji": "👻",
     "bg": "linear-gradient(135deg,#1c1c28,#3d3d55)"},
    {"id": "crown", "label": "Gold Crown", "emoji": "👑",
     "bg": "linear-gradient(135deg,#2a1e00,#8a6508)"},
    {"id": "spade", "label": "Spade", "emoji": "♠️",
     "bg": "linear-gradient(135deg,#000,#2a2100)"},
    {"id": "dice", "label": "Dice", "emoji": "🎲",
     "bg": "linear-gradient(135deg,#141414,#5a4300)"},
    {"id": "guitar", "label": "Guitar", "emoji": "🎸",
     "bg": "linear-gradient(135deg,#160b2e,#5a1e8a)"},
    {"id": "fire", "label": "Fire", "emoji": "🔥",
     "bg": "linear-gradient(135deg,#2a0a00,#8a2a00)"},
    {"id": "pirate", "label": "Pirate", "emoji": "🏴‍☠️",
     "bg": "linear-gradient(135deg,#0d1a1a,#0e4a4a)"},
    {"id": "star", "label": "Fallen Star", "emoji": "⭐",
     "bg": "linear-gradient(135deg,#10101e,#6a5a00)"},
]
PROFILE_BANNERS = {
    "black-gold": "linear-gradient(135deg,#000,#2a2100 60%,#8a6508)",
    "emo-purple": "linear-gradient(135deg,#0d0518,#3a0e5a 60%,#7b2ff7)",
    "blood-red": "linear-gradient(135deg,#120202,#5a0e14 60%,#a4262c)",
    "toxic-green": "linear-gradient(135deg,#021202,#0e4a1e 60%,#39ff14)",
    "midnight-blue": "linear-gradient(135deg,#020612,#0e2a5a 60%,#00a2c2)",
    "hot-pink": "linear-gradient(135deg,#180212,#5a0e3a 60%,#ff2e88)",
}
PROFILE_BIOS = [
    "here for the jackpot 🎡", "tool > everything",
    "metallica on repeat 🎸", "emo never dies 🖤",
    "all in or nothing", "professional folder",
    "blackjack is my personality", "goth casino gremlin 🦇",
    "chasing the pirate token 🏴‍☠️", "vip energy only 👑",
]

# =====================================================
# 🎸 MUSIC PLAYER — EDIT THE PLAYLIST!
# =====================================================
# Add/remove songs here. "src" is an audio file URL — leave it empty
# for silent mode (player still works, just no sound yet). When you
# have an mp3 link, paste it in "src" and that song will play.
# "art" is the album picture shown in the player.
MUSIC_TRACKS = [
    {"artist": "Tool", "title": "Schism", "album": "Lateralus", "duration": 407,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music113/v4/fb/99/8c/fb998c1e-1a11-2434-0fa7-0d90beba5d2b/886447824764.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Tool", "title": "Forty Six & 2", "album": "Ænima", "duration": 364,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music113/v4/be/e3/59/bee35988-338f-f01a-6271-ceefdd3f8925/886447824757.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Tool", "title": "Lateralus", "album": "Lateralus", "duration": 564,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music113/v4/fb/99/8c/fb998c1e-1a11-2434-0fa7-0d90beba5d2b/886447824764.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Tool", "title": "Sober", "album": "Ænima", "duration": 364,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music113/v4/be/e3/59/bee35988-338f-f01a-6271-ceefdd3f8925/886447824757.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Metallica", "title": "Master of Puppets", "album": "Master of Puppets (Deluxe Box Set)", "duration": 515,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music114/v4/b8/5a/82/b85a8259-60d9-bfaa-770a-2baac8380e87/858978005196.png/300x300bb.jpg", "src": ""},
    {"artist": "Metallica", "title": "One", "album": "...And Justice for All (Deluxe Box Set)", "duration": 446,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/b5/f3/83/b5f38312-5b95-9a09-fcb9-5622dd5ea077/858978005820.png/300x300bb.jpg", "src": ""},
    {"artist": "Metallica", "title": "Enter Sandman", "album": "Metallica (Deluxe Box Set)", "duration": 331,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/2e/94/95/2e9495d7-dfe3-ddc8-87ef-6ef797a60218/850007452056.png/300x300bb.jpg", "src": ""},
    {"artist": "Metallica", "title": "Fade to Black", "album": "Ride the Lightning (Remastered) [2016 Remastered Version]", "duration": 417,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Features125/v4/0f/7a/74/0f7a7472-92fa-e77d-384a-1e4304705e83/dj.jbiruenb.png/300x300bb.jpg", "src": ""},
    {"artist": "Black Sabbath", "title": "War Pigs", "album": "Paranoid", "duration": 474,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/be/27/91/be279120-2285-16c6-c7ba-9d6643d4a948/075992732727.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Led Zeppelin", "title": "Kashmir", "album": "Physical Graffiti (Remastered)", "duration": 517,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/82/6c/5d/826c5d66-67b7-62f2-4d78-dd3c7b415e08/dj.pifhrvpa.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Pink Floyd", "title": "Comfortably Numb", "album": "The Wall", "duration": 382,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music221/v4/3e/17/ec/3e17ec6d-f980-c64f-19e0-a6fd8bbf0c10/886445635850.jpg/300x300bb.jpg", "src": ""},
    {"artist": "AC/DC", "title": "Back in Black", "album": "Back In Black", "duration": 256,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/1e/14/58/1e145814-281a-58e0-3ab1-145f5d1af421/886443673441.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Rush", "title": "Tom Sawyer", "album": "Moving Pictures (40th Anniversary Super Deluxe)", "duration": 276,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music126/v4/9e/84/e9/9e84e984-e923-de7d-16e5-982b2cdd1d98/21UMGIM68387.rgb.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Iron Maiden", "title": "The Trooper", "album": "Piece of Mind (2015 Remaster)", "duration": 252,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music126/v4/f8/cd/38/f8cd3816-a840-209a-e9f6-cf3f3e47da21/0881034134455.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Judas Priest", "title": "Painkiller", "album": "Painkiller (Bonus Track Version)", "duration": 365,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/d0/f4/d9/d0f4d907-d333-1c26-703d-7245a348a519/dj.xjjnnhmb.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Megadeth", "title": "Holy Wars... The Punishment Due", "album": "Rust In Peace (2004 Remix / Expanded Edition)", "duration": 395,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music116/v4/1d/98/fa/1d98fa0e-9d9f-b259-12c7-dca7ef1f6fa8/13UABIM52455.rgb.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Pantera", "title": "Cowboys from Hell", "album": "Cowboys from Hell (Deluxe Edition)", "duration": 422,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music124/v4/78/61/6c/78616c29-9999-48f7-cea9-8ed5794dbcaa/mzi.htnwpowi.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Alice in Chains", "title": "Would?", "album": "Dirt (Remastered)", "duration": 206,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music112/v4/54/26/62/5426627b-4707-7867-acc0-ce616d250381/074645247526.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Soundgarden", "title": "Black Hole Sun", "album": "Superunknown (20th Anniversary)", "duration": 318,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music221/v4/ae/b6/d6/aeb6d672-2004-41eb-ccba-e2964643a2bc/06UMGIM18607.rgb.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Rage Against the Machine", "title": "Killing in the Name", "album": "The Battle of Mexico City (Live)", "duration": 308,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music114/v4/b0/8c/dd/b08cdd66-9c18-b724-5b50-770007804f0e/886448665946.jpg/300x300bb.jpg", "src": ""},
    {"artist": "System of a Down", "title": "Chop Suey!", "album": "Toxicity", "duration": 210,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/82/51/52/825152b4-9423-b23b-c036-cc67ead732d4/888888046775.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Mastodon", "title": "Blood and Thunder", "album": "Leviathan", "duration": 228,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music124/v4/6c/63/d8/6c63d817-9e0b-07a3-a756-e468186302cb/s06.qdagdxdw.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Opeth", "title": "Ghost of Perdition", "album": "Ghost Reveries", "duration": 629,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music/43/e7/5c/mzi.blsuoftj.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Dream Theater", "title": "Pull Me Under", "album": "Images and Words", "duration": 493,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/62/02/e1/6202e1a9-e297-848e-c3c2-e4571fc8d2e0/mzi.opgeoigt.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Deep Purple", "title": "Highway Star", "album": "Machine Head", "duration": 366,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/09/70/d0/0970d0fa-a46d-049b-125c-d131171fce1c/603497877393.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Dio", "title": "Holy Diver", "album": "Holy Diver", "duration": 354,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/e4/8e/9a/e48e9aa6-1488-8b71-82eb-0b856d1034d2/mzm.txbqniop.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Ozzy Osbourne", "title": "Crazy Train", "album": "Blizzard of Ozz (40th Anniversary Expanded Edition)", "duration": 293,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music114/v4/92/06/bd/9206bdb3-453a-db69-44f4-c4b5bfe33510/886448748045.jpg/300x300bb.jpg", "src": ""},
    {"artist": "Guns N' Roses", "title": "Sweet Child O' Mine", "album": "Appetite For Destruction", "duration": 356,
     "art": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/a0/4d/c4/a04dc484-03cc-02aa-fa82-5334fcb4bc16/18UMGIM24878.rgb.jpg/300x300bb.jpg", "src": ""},
]

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,24}$")

app = Flask(__name__)
_CURRENT_STATE = {}

@app.after_request
def compress_response(response):
    """Gzip big pages (admin/friends) so they load fast on phones."""
    if (
        response.status_code == 200
        and "gzip" in request.headers.get("Accept-Encoding", "")
        and response.content_type.startswith(("text/html", "application/json"))
        and not response.headers.get("Content-Encoding")
    ):
        data = response.get_data()
        if len(data) > 1024:
            import gzip as _gzip
            response.set_data(_gzip.compress(data, compresslevel=6))
            response.headers["Content-Encoding"] = "gzip"
            response.headers["Content-Length"] = str(len(response.get_data()))
            response.headers["Vary"] = "Accept-Encoding"
    return response
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE") == "1",
)

# =====================================================
# PASSWORDS (same hash format as the terminal version)
# =====================================================

def hash_password(password):
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 100000
    ).hex()
    return salt + "$" + hashed


def verify_password(password, stored):
    if not stored or "$" not in stored:
        return False
    salt, hashed = stored.split("$", 1)
    check = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), 100000
    ).hex()
    return secrets.compare_digest(check, hashed)


def locked_password_hash():
    """A hash of a random secret nobody knows: account cannot log in."""
    return hash_password(secrets.token_hex(32))


# =====================================================
# STATE / STORAGE
# =====================================================

def default_account(username, password_hash, admin=False, **overrides):
    account = {
        "username": username,
        "password": password_hash,
        "balance": 1000,
        "admin": admin,
        "banned": False,
        "vip": False,
        "last_bonus": "",
        "last_login": "",
        "inventory": {},
        "shop_purchases": {},
        "vip_revocation_notice": "",
        "vip_mystery_date": "",
        "vip_refund_date": "",
        "vip_refund_used": False,
        "vip_purchase_date": "",
        "vip_daily_save_date": "",
        "must_reset_password": False,
        "friend_code": "",
        "pirate_tokens": 0,
        "vbucks": 0,
        "vbuck_cards": [],
        "free_lootboxes": 0,
        "win_streak": 0,
        "best_win_streak": 0,
        "force_win": False,
        "loan_debt": 0,
        "bot": False,
        "loans_taken": 0,
        "redeemed_promos": [],
        "lootbox_history": [],
        "friends": [],
        "friend_requests": [],
        "last_seen": 0,
        "godly": False,
        "xp": 0,
        "stats": {},
        "achievements": [],
        "prestige": 0,
        "daily_day": 0,
        "daily_last": "",
        "frame": "gold",
        "card_back": "classic",
        "pending_admin_ticket": False,
        "clan": "",
        "pet": "",
        "biggest_win": 0,
        "season_claimed": [],
        "referred_by": "",
        "presence": "auto",
        "display_name": "",
        "bio": "",
        "avatar": "",
        "banner": "black-gold",
        "favorite": "",
    }
    account.update(overrides)
    return account


def default_state():
    """First-run state.

    Legacy balances/usernames from the terminal game are preserved, but
    legacy password hashes deliberately are not (they were public).
    Set SEED_LEGACY=0 for a completely fresh casino.
    """
    state = {"accounts": {}, "messages": [], "games": {}, "tables": {},
             "community_wins": 0, "milestone_claimed": False,
             "tickets": [],
             "jackpot_amount": 10000000,
             "jackpot_updated": 0,
             "jackpot_history": [],
             "community_pool": 0,
             "community_claims": {},
             "server_online": True,
             "server_message": "The casino is down for maintenance. "
                               "Check back soon!"}
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    state["accounts"]["ADMIN"] = default_account(
        "ADMIN",
        hash_password(admin_password) if admin_password else locked_password_hash(),
        admin=True,
        must_reset_password=not bool(admin_password),
    )
    if os.environ.get("SEED_LEGACY", "1") != "0":
        state["accounts"]["ADMIN"].update(
            balance=1250, vip=True,
            last_bonus="2026-12-26", last_login="2026-12-26",
            vip_purchase_date="2026-12-26",
        )
        state["accounts"]["JamesWW2"] = default_account(
            "JamesWW2",
            locked_password_hash(),
            balance=1250,
            last_bonus="2026-12-26",
            last_login="2026-12-26",
            must_reset_password=True,
        )
        state["messages"].append({
            "sender": "JamesWW2",
            "recipient": "ADMIN",
            "message": "can i have vip since im the first player?!",
            "read": False,
            "date": "2026-12-26",
        })
    return state


def normalize_state(state):
    if not isinstance(state, dict):
        state = {}
    state.setdefault("accounts", {})
    state.setdefault("messages", [])
    state.setdefault("games", {})
    state.setdefault("tables", {})
    state.setdefault("community_wins", 0)
    state.setdefault("milestone_claimed", False)
    state.setdefault("tickets", [])
    state.setdefault("jackpot_amount", JACKPOT_START)
    if not state.get("jackpot_updated"):
        state["jackpot_updated"] = time.time()
    state.setdefault("jackpot_history", [])
    state.setdefault("community_pool", 0)
    state.setdefault("community_claims", {})
    if "admin_abuse" not in state:
        state["admin_abuse"] = {
            "active": True, "amount": 1000000, "claimed": [],
            "started": time.time(),
        }
    state.setdefault("server_online", True)
    state.setdefault(
        "server_message",
        "The casino is down for maintenance. Check back soon!",
    )
    if not isinstance(state["tables"], dict):
        state["tables"] = {}
    if not isinstance(state["accounts"], dict):
        state["accounts"] = {}
    if not isinstance(state["messages"], list):
        state["messages"] = []
    if not isinstance(state["games"], dict):
        state["games"] = {}
    if "ADMIN" not in state["accounts"]:
        admin_password = os.environ.get("ADMIN_PASSWORD", "")
        state["accounts"]["ADMIN"] = default_account(
            "ADMIN",
            hash_password(admin_password) if admin_password else locked_password_hash(),
            admin=True,
            must_reset_password=not bool(admin_password),
        )
    if "BotBandit" in state["accounts"] and \
            "BanditBob" not in state["accounts"]:
        state["accounts"]["BanditBob"] = state["accounts"].pop("BotBandit")
        for _account in state["accounts"].values():
            for _field in ("friends", "friend_requests"):
                _account[_field] = [
                    "BanditBob" if n == "BotBandit" else n
                    for n in _account.get(_field, [])
                ]
    for username, account in state["accounts"].items():
        base = default_account(username, account.get("password", ""))
        for key, value in base.items():
            account.setdefault(key, value)
        account["username"] = username
        # Granted admin STAYS granted. Owner accounts are always admin.
        account["admin"] = bool(account.get("admin")) or username in (
            "ADMIN", "JamesWW2",
        )
        if not isinstance(account.get("inventory"), dict):
            account["inventory"] = {}
        if not isinstance(account.get("shop_purchases"), dict):
            account["shop_purchases"] = {}
        for item_id in POWERUPS:
            account["inventory"].setdefault(item_id, 0)
        for field in ("friends", "friend_requests"):
            if not isinstance(account.get(field), list):
                account[field] = []
            account[field] = [
                name for name in account[field]
                if isinstance(name, str) and name in state["accounts"]
                and name != username
            ]
        for field in ("redeemed_promos", "lootbox_history", "vbuck_cards"):
            if not isinstance(account.get(field), list):
                account[field] = []
        # V-Bucks are cards, not currency: turn any old balance into cards.
        old_vbucks = int(account.get("vbucks") or 0)
        if old_vbucks > 0:
            for denomination in (13000, 5000, 1000):
                while old_vbucks >= denomination:
                    account["vbuck_cards"].append({
                        "amount": denomination, "opened": False,
                        "date": str(date.today()),
                    })
                    old_vbucks -= denomination
            if old_vbucks > 0:
                account["vbuck_cards"].append({
                    "amount": old_vbucks, "opened": False,
                    "date": str(date.today()),
                })
            account["vbucks"] = 0
    assign_friend_codes(state)
    prune_tables(state)
    ensure_bots(state)
    if state.get("server_online", True):
        simulate_bots(state)
    return state


WIPE_UNDO_SECONDS = 3600  # 1 hour to undo a hard wipe


def wipe_backup_minutes_left(state):
    backup = state.get("wipe_backup")
    if not backup:
        return None
    left = WIPE_UNDO_SECONDS - (time.time() - backup.get("ts", 0))
    if left <= 0:
        state.pop("wipe_backup", None)
        return None
    return max(1, int(left // 60))


def ensure_bots(state):
    roster = {spec["username"] for spec in BOTS}
    for name in list(state["accounts"]):
        account = state["accounts"][name]
        if account.get("bot") and name not in roster:
            del state["accounts"][name]
            state.get("games", {}).pop(name, None)
            cleanup_user_references(state, name)
            state["messages"] = [
                msg for msg in state.get("messages", [])
                if msg["sender"].lower() != name.lower()
                and msg["recipient"].lower() != name.lower()
            ]
            state["tickets"] = [
                t for t in state.get("tickets", [])
                if t["username"].lower() != name.lower()
            ]
    if state.get("bots_disabled"):
        return
    for spec in BOTS:
        name = spec["username"]
        if name not in state["accounts"]:
            account = default_account(
                name, locked_password_hash(), balance=spec["balance"],
                vip=spec["vip"], bot=True, must_reset_password=True,
            )
            state["accounts"][name] = account
    assign_friend_codes(state)
    # Online count drifts with dips and spikes through the day.
    now = time.time()
    bots = [spec["username"] for spec in BOTS]
    if now - float(state.get("bot_online_updated") or 0) > 4:
        state["bot_online_updated"] = now
        import math
        wave = math.sin(now / 900) * 70 + math.sin(now / 211) * 35
        spike = random.choice([0, 0, 0, 60, -50, 90])
        target = int(190 + wave + spike + random.randint(-15, 15))
        if time.time() < float(state.get("abuse_surge_until") or 0):
            target = random.randint(1020, 1180)
        state["bot_online_target"] = max(
            60, min(len(bots), target))
    online_count = int(state.get("bot_online_target") or 190)
    if online_count > len(bots):
        online_count = 190
        state["bot_online_target"] = 190
    # Activity history for the admin chart (sample every ~30s).
    history = state.setdefault("activity_history", [])
    if not history or now - history[-1][0] > 30:
        history.append([now, online_count])
        state["activity_history"] = history[-288:]
    start = int(now // 180) % len(bots)
    for i, name in enumerate(bots):
        account = state["accounts"].get(name)
        if not account:
            continue
        if (i - start) % len(bots) < online_count \
                and not account.get("banned"):
            account["last_seen"] = now
            account["presence"] = (
                "idle" if i % 5 == 0 else "online"
            )
        elif float(account.get("last_seen") or 0) > now - 90:
            # This bot is in the offline part of the rotation.
            account["last_seen"] = now - 300 - (i * 37) % 3600
            account["presence"] = "offline"
        if account.get("balance", 0) < 1000:
            account["balance"] = random.choice([5000, 10000, 25000])
        if not account.get("avatar"):
            presets = all_avatar_presets()
            seed = sum(ord(ch) for ch in name)
            account["avatar"] = presets[seed % len(presets)]["id"]
            account["bio"] = PROFILE_BIOS[seed % len(PROFILE_BIOS)]
            account["banner"] = list(PROFILE_BANNERS)[
                seed % len(PROFILE_BANNERS)
            ]
            account["favorite"] = random.choice(
                ["Tool", "Metallica", "Black Sabbath", "Pink Floyd",
                 "Rush", "Iron Maiden", "Pantera", "Opeth"]
            )


def settle_event(state, key):
    event = state.get(key)
    if not event or event.get("settled"):
        return
    event["settled"] = True
    damage = event.get("damage", {})
    total = sum(damage.values()) or 1
    if key == "heist":
        for name, dealt in damage.items():
            account = state["accounts"].get(name)
            if account:
                share = round(event["loot"] * dealt / total, 2)
                account["balance"] = round(
                    account["balance"] + share, 2)
                state["messages"].append({
                    "sender": "ADMIN", "recipient": name,
                    "message": f"💥 THE VAULT CRACKED! Your heist "
                               f"share: {money(share)}",
                    "ts": time.time(),
                })
    else:
        if damage:
            winner = max(damage, key=damage.get)
            account = state["accounts"].get(winner)
            if account:
                account["balance"] = round(
                    account["balance"] + event["loot"], 2)
                state["messages"].append({
                    "sender": "ADMIN", "recipient": winner,
                    "message": f"👹 BOSS SLAIN! You dealt the most "
                               f"damage and won {money(event['loot'])}!",
                    "ts": time.time(),
                })


def simulate_bots(state):
    """Bots play solo games in the background, at most once a minute."""
    now = time.time()
    if now - float(state.get("last_bot_tick") or 0) < 60:
        return
    state["last_bot_tick"] = now
    if random.random() < 0.7:
        chat = state.setdefault("global_chat", [])
        speaker = random.choice([b["username"] for b in BOTS])
        if speaker in state["accounts"] and not state["accounts"][
            speaker
        ].get("banned"):
            chat.append({
                "sender": speaker,
                "text": random.choice(BOT_CHAT_LINES),
                "ts": now,
            })
            state["global_chat"] = chat[-100:]
    online_bots = [
        spec["username"] for spec in BOTS
        if is_online(state["accounts"].get(spec["username"], {}))
        and not state["accounts"].get(spec["username"], {}).get("banned")
    ]
    # Bots spin the jackpot wheel too — 0.0000001% chance each.
    for name in random.sample(online_bots, min(3, len(online_bots))):
        account = state["accounts"][name]
        if account["balance"] < WHEEL_SPIN_COST:
            continue
        account["balance"] = round(account["balance"] - WHEEL_SPIN_COST, 2)
        jackpot = materialize_jackpot(state) + WHEEL_SPIN_COST
        state["jackpot_amount"] = jackpot
        state["jackpot_updated"] = now
        if account.get("force_win") or \
                random.random() < BOT_JACKPOT_WIN_CHANCE:
            account["balance"] = round(account["balance"] + jackpot, 2)
            state.setdefault("jackpot_history", []).append(
                f"{date.today()}: {name} won {money(jackpot)}"
            )
            state["jackpot_history"] = state["jackpot_history"][-20:]
            state["jackpot_amount"] = JACKPOT_RESET
            state["jackpot_updated"] = now
            record_result(state, name, "win")
    # Players take from the community money pool too.
    pool = float(state.get("community_pool") or 0)
    if pool > 0:
        claims = state.setdefault("community_claims", {})
        for name in random.sample(online_bots,
                                  min(4, len(online_bots))):
            if pool <= 0:
                break
            if random.random() > 0.65:
                continue
            claimed = float(claims.get(name, 0))
            allowance = COMMUNITY_POOL_MAX_PER_PERSON - claimed
            if allowance <= 0:
                continue
            take = round(min(
                pool, allowance,
                random.choice([100000, 250000, 500000, 1000000,
                               2500000, 5000000]),
            ), 2)
            account = state["accounts"][name]
            account["balance"] = round(account["balance"] + take, 2)
            claims[name] = round(claimed + take, 2)
            pool = round(pool - take, 2)
        state["community_pool"] = pool
        if pool <= 0:
            state["community_pool"] = 0
            state["community_claims"] = {}
    # Golden hour: rare random double-payout hour.
    if not golden_hour_active(state) and random.random() < 0.02:
        state["golden_until"] = now + 3600
        chat = state.setdefault("global_chat", [])
        chat.append({"sender": "ADMIN",
                     "text": "🌟 GOLDEN HOUR! All payouts DOUBLED "
                             "for 1 hour!",
                     "ts": now})
        state["global_chat"] = chat[-100:]
    # Background players chip away at the heist vault and boss.
    for key in ("heist", "boss"):
        event = state.get(key)
        if event and event.get("hp", 0) > 0 and online_bots:
            for name in random.sample(
                    online_bots, min(3, len(online_bots))):
                damage = random.choice(
                    [10000, 25000, 50000, 100000])
                event["hp"] = max(0, event["hp"] - damage)
                event.setdefault("damage", {})[name] = (
                    event.get("damage", {}).get(name, 0) + damage
                )
            if event["hp"] <= 0:
                settle_event(state, key)
    # Sometimes a player sees "account locked" and opens a ticket
    # for JamesWW2 / the admins, with a password-reset option in it.
    if online_bots and \
            now - float(state.get("last_password_reset_msg") or 0) > 45 and \
            random.random() < 0.75:
        state["last_password_reset_msg"] = now
        for sender in random.sample(
                online_bots, min(2, len(online_bots))):
            already_open = any(
                t.get("username") == sender
                and t.get("kind") == "password_reset"
                and t.get("status") == "open"
                for t in state.get("tickets", [])
            )
            if already_open:
                continue
            state.setdefault("tickets", []).append({
                "id": secrets.token_hex(4),
                "username": sender,
                "subject": random.choice([
                    "account locked — password reset pls",
                    "password locked — reset pls",
                    "account locked?? help",
                    "password locked, can't log in",
                ]),
                "kind": "password_reset",
                "status": "open",
                "created": now,
                "messages": [{
                    "sender": sender,
                    "text": random.choice(BOT_PASSWORD_RESET_MESSAGES),
                    "ts": now,
                }],
            })
    for name in random.sample(online_bots, min(6, len(online_bots))):
        account = state["accounts"][name]
        bet = random.choice([50, 100, 250, 500])
        if random.random() < 0.46:
            account["balance"] = round(account["balance"] + bet, 2)
            record_result(state, name, "win")
        else:
            account["balance"] = round(max(0, account["balance"] - bet), 2)
            record_result(state, name, "loss")


_STATE_LOCK = threading.RLock()


def _database_url():
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


_STATE_CACHE = {"state": None, "dirty": False, "saver_started": False,
                "last_maintenance": 0}


def _load_state_from_db():
    url = _database_url()
    if url:
        import psycopg

        with psycopg.connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS casino_state "
                    "(id INTEGER PRIMARY KEY, data JSONB NOT NULL)"
                )
                cur.execute(
                    "INSERT INTO casino_state (id, data) VALUES (1, %s::jsonb) "
                    "ON CONFLICT (id) DO NOTHING",
                    (json.dumps(default_state()),),
                )
                cur.execute("SELECT data FROM casino_state WHERE id = 1")
                row = cur.fetchone()
            conn.commit()
        return normalize_state(row[0] if row else default_state())
    db_path = os.environ.get(
        "CASINO_DB",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "casino.db"),
    )
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS casino_state "
            "(id INTEGER PRIMARY KEY, data TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO casino_state (id, data) VALUES (1, ?)",
            (json.dumps(default_state()),),
        )
        row = conn.execute(
            "SELECT data FROM casino_state WHERE id = 1"
        ).fetchone()
        conn.commit()
        return normalize_state(
            json.loads(row[0]) if row else default_state()
        )
    finally:
        conn.close()


def _save_state_snapshot(snapshot_json):
    url = _database_url()
    if url:
        import psycopg

        with psycopg.connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE casino_state SET data = %s::jsonb WHERE id = 1",
                    (snapshot_json,),
                )
            conn.commit()
        return
    db_path = os.environ.get(
        "CASINO_DB",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "casino.db"),
    )
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute(
            "UPDATE casino_state SET data = ? WHERE id = 1",
            (snapshot_json,),
        )
        conn.commit()
    finally:
        conn.close()


def _background_saver():
    """Persist the cached state to the database every couple of seconds
    when it changed, so requests never wait on the database."""
    while True:
        time.sleep(2)
        snapshot = None
        with _STATE_LOCK:
            if _STATE_CACHE["dirty"] and _STATE_CACHE["state"] is not None:
                snapshot = json.dumps(_STATE_CACHE["state"])
                _STATE_CACHE["dirty"] = False
        if snapshot is not None:
            try:
                _save_state_snapshot(snapshot)
            except Exception:
                with _STATE_LOCK:
                    _STATE_CACHE["dirty"] = True


def _ensure_state_cache():
    if _STATE_CACHE["state"] is None:
        _STATE_CACHE["state"] = _load_state_from_db()
        _STATE_CACHE["dirty"] = True
    if not _STATE_CACHE["saver_started"]:
        _STATE_CACHE["saver_started"] = True
        threading.Thread(target=_background_saver, daemon=True).start()
    # Periodic upkeep (presence rotation, background play, pruning)
    # instead of doing it on every single request.
    now = time.time()
    if now - _STATE_CACHE["last_maintenance"] > 4:
        _STATE_CACHE["last_maintenance"] = now
        state = _STATE_CACHE["state"]
        prune_tables(state)
        ensure_bots(state)
        if state.get("server_online", True):
            simulate_bots(state)
        _STATE_CACHE["dirty"] = True
    return _STATE_CACHE["state"]


@contextmanager
def state_transaction():
    """Fast path: state lives in memory (one worker), saved to the
    database in the background every ~2 seconds when it changes."""
    with _STATE_LOCK:
        state = _ensure_state_cache()
        _CURRENT_STATE["state"] = state
        yield state
        _STATE_CACHE["dirty"] = True


def sync_admin_password_from_env():
    """If ADMIN_PASSWORD is set, make it the ADMIN password (recovery path)."""
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    if not admin_password:
        return
    with state_transaction() as state:
        admin = state["accounts"]["ADMIN"]
        if not verify_password(admin_password, admin.get("password", "")):
            admin["password"] = hash_password(admin_password)
        admin["must_reset_password"] = False
        admin["banned"] = False


# =====================================================
# HELPERS
# =====================================================

def money(amount):
    return f"${float(amount):,.2f}"


def find_username(state, username):
    for saved in state["accounts"]:
        if saved.lower() == (username or "").lower():
            return saved
    return None


def claim_login_rewards(account):
    """Returns a list of human-readable reward messages."""
    today = str(date.today())
    if account.get("last_bonus") == today:
        return []
    messages = []
    base_bonus = 250
    account["balance"] += base_bonus
    messages.append(f"Daily login bonus received: {money(base_bonus)}!")
    if account.get("vip"):
        vip_extra = VIP_DAILY_BONUS
        loyalty = base_bonus * 0.25
        account["balance"] += vip_extra + loyalty
        messages.append(f"VIP daily bonus: {money(vip_extra)}!")
        messages.append(f"VIP loyalty bonus (25%): {money(loyalty)}!")
    account["last_bonus"] = today
    return messages


def daily_shop_items(account):
    today = str(date.today())
    seed = int(today.replace("-", ""))
    eligible = [
        item_id for item_id, item in POWERUPS.items()
        if account.get("vip") or not item.get("vip_only")
    ]
    return random.Random(seed).sample(eligible, min(3, len(eligible)))


def shop_price(account, item_id):
    price = POWERUPS[item_id]["price"]
    if account.get("vip"):
        price = round(price * (1 - VIP_SHOP_DISCOUNT), 2)
    return price


# --- Blackjack primitives (preserved rules) ---

def create_deck():
    suits = ["Hearts", "Diamonds", "Clubs", "Spades"]
    ranks = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
    deck = [[rank, suit] for suit in suits for rank in ranks]
    random.shuffle(deck)
    return deck


def card_value(card):
    rank = card[0]
    if rank in ("J", "Q", "K"):
        return 10
    if rank == "A":
        return 11
    return int(rank)


def hand_value(hand):
    total = sum(card_value(card) for card in hand)
    aces = sum(1 for card in hand if card[0] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def apply_vip_loss_refund(account, bet, notes):
    if not account.get("vip"):
        return
    today = str(date.today())
    if account.get("vip_refund_date") == today:
        return
    refund = min(float(bet), VIP_DAILY_REFUND_CAP)
    account["balance"] += refund
    account["vip_refund_date"] = today
    account["vip_refund_used"] = True
    notes.append(f"VIP loss protection: {money(refund)} refunded!")


def maybe_award_pirate_token(state, username):
    """5% chance to drop a Pirate Token on a win. Returns True if dropped."""
    account = state["accounts"].get(username)
    if account and random.random() < PIRATE_TOKEN_CHANCE:
        account["pirate_tokens"] = int(account.get("pirate_tokens") or 0) + 1
        return True
    return False


def give_vbuck_card(account, amount):
    account.setdefault("vbuck_cards", []).append({
        "amount": int(amount), "opened": False, "date": str(date.today()),
    })


def current_jackpot(state):
    """Jackpot is always going up."""
    raw = state.get("jackpot_amount")
    amount = float(JACKPOT_START if raw is None else raw)
    updated = float(state.get("jackpot_updated") or time.time())
    grown = amount + max(0, time.time() - updated) * JACKPOT_GROWTH_PER_SECOND
    return round(grown, 2)


def materialize_jackpot(state):
    state["jackpot_amount"] = current_jackpot(state)
    state["jackpot_updated"] = time.time()
    return state["jackpot_amount"]


def run_server_tests(state):
    """Admin self-test: check everything, report anything that's off."""
    results = []

    def add(name, ok, detail):
        results.append({"name": name, "ok": bool(ok), "detail": detail})

    accounts = state.get("accounts", {})
    server_online = bool(state.get("server_online", True))

    add("Accounts loaded", len(accounts) > 0,
        f"{len(accounts)} accounts in the database")
    add("Main ADMIN account", "ADMIN" in accounts
        and accounts["ADMIN"].get("admin"),
        "ADMIN exists and is admin" if "ADMIN" in accounts
        else "ADMIN account is MISSING")
    admins = [n for n, a in accounts.items() if a.get("admin")]
    add("Admins", len(admins) >= 1,
        f"{len(admins)} admin(s): {', '.join(admins[:6])}")

    codes = [a.get("friend_code") for a in accounts.values()]
    dupes = sorted({c for c in codes if codes.count(c) > 1})
    add("Friend codes unique", not dupes,
        "all unique" if not dupes else f"DUPLICATE codes: {dupes}")
    add("Friend codes present", all(codes),
        "every account has a code" if all(codes)
        else "some accounts are MISSING friend codes")

    bad_balances = [n for n, a in accounts.items()
                    if not isinstance(a.get("balance"), (int, float))
                    or a["balance"] != a["balance"]]
    add("Balances valid", not bad_balances,
        "all balances are real numbers" if not bad_balances
        else f"BROKEN balances: {bad_balances[:6]}")
    total_money = sum(a.get("balance", 0) for a in accounts.values()
                      if isinstance(a.get("balance"), (int, float)))
    add("Total player money", True, money(total_money))

    bots = [n for n, a in accounts.items() if a.get("bot")]
    bots_online = sum(1 for n in bots if is_online(accounts[n]))
    add("Players online", len(bots) >= 500,
        f"{bots_online} of {len(bots)} players online right now"
        + ("" if len(bots) >= 500 else " — fewer than expected!"))

    tables = state.get("tables", {})
    stuck_bets = []
    ghost_players = []
    for table in tables.values():
        for player in table.get("players", []):
            if player["username"] not in accounts:
                ghost_players.append(player["username"])
            if not server_online and (
                    player.get("ante") or player.get("pair_plus")
                    or player.get("play_bet")):
                stuck_bets.append(player["username"])
    add("Card tables", not ghost_players,
        f"{len(tables)} open table(s)"
        + (f" — GHOST players: {ghost_players[:6]}" if ghost_players
           else ", all players real"))
    if not server_online:
        add("Shutdown refunds", not stuck_bets,
            "no unsettled bets — everyone was refunded"
            if not stuck_bets
            else f"UNREFUNDED bets still on tables: {stuck_bets[:6]}")
        solo_stuck = [n for n, a in accounts.items()
                      if (a.get("blackjack") or {}).get("phase") == "player"]
        add("Solo blackjack shutdown", not solo_stuck,
            "no solo hands stuck mid-game" if not solo_stuck
            else f"STUCK solo hands: {solo_stuck[:6]}")

    jackpot = current_jackpot(state)
    add("Jackpot wheel", jackpot >= 0,
        f"jackpot at {money(jackpot)}, growing "
        f"{money(JACKPOT_GROWTH_PER_SECOND)}/sec")

    tickets = state.get("tickets", [])
    open_tickets = sum(1 for t in tickets if t.get("status") == "open")
    add("Support tickets", True,
        f"{len(tickets)} ticket(s), {open_tickets} open")

    add("Promo codes", len(PROMO_CODES) > 0,
        f"{len(PROMO_CODES)} code(s) configured: "
        + ", ".join(PROMO_CODES))
    add("Lootbox", LOOTBOX_COST > 0 and bool(LOOTBOX_PRIZES),
        f"spin {money(LOOTBOX_COST)}, {len(LOOTBOX_PRIZES)} prize types")
    add("Music player", len(MUSIC_TRACKS) > 0,
        f"{len(MUSIC_TRACKS)} tracks loaded")
    add("Community milestone", True,
        f"{state.get('community_wins', 0)}/{COMMUNITY_MILESTONE_WINS} wins"
        + (" — claimed" if state.get("milestone_claimed") else ""))
    add("Server status", True,
        "ONLINE — players can play" if server_online
        else "OFF — players see the down screen, admin bypasses")
    required_routes = {"index", "blackjack", "poker", "lootbox", "wheel",
                       "friends", "admin", "tickets", "login", "register"}
    have_routes = {rule.endpoint for rule in app.url_map.iter_rules()}
    missing = sorted(required_routes - have_routes)
    add("Pages/routes", not missing,
        "all main pages exist" if not missing
        else f"MISSING pages: {missing}")
    return results


ACHIEVEMENTS = [
    ("first_win", "🏆 First Win", "Win any game", 5000,
     lambda a: a.get("stats", {}).get("wins", 0) >= 1),
    ("wins_10", "🔥 10 Wins", "Win 10 games", 25000,
     lambda a: a.get("stats", {}).get("wins", 0) >= 10),
    ("wins_100", "👑 100 Wins", "Win 100 games", 250000,
     lambda a: a.get("stats", {}).get("wins", 0) >= 100),
    ("streak_5", "⚡ 5 Win Streak", "Best streak of 5", 50000,
     lambda a: int(a.get("best_win_streak") or 0) >= 5),
    ("streak_10", "💀 10 Win Streak", "Best streak of 10", 500000,
     lambda a: int(a.get("best_win_streak") or 0) >= 10),
    ("games_50", "🎲 Regular", "Play 50 games", 20000,
     lambda a: a.get("stats", {}).get("games", 0) >= 50),
    ("rich", "💰 Millionaire", "Hold $1,000,000", 100000,
     lambda a: float(a.get("balance") or 0) >= 1000000),
    ("billionaire", "✨ Billionaire", "Hold $1,000,000,000", 10000000,
     lambda a: float(a.get("balance") or 0) >= 1000000000),
    ("vip", "👑 VIP", "Become VIP", 10000,
     lambda a: bool(a.get("vip"))),
    ("godly", "✨ GODLY", "Become GODLY", 1000000,
     lambda a: bool(a.get("godly"))),
    ("slots_jackpot", "🎰 Slots Jackpot", "Hit three crowns on slots",
     500000, lambda a: a.get("stats", {}).get("slots_jackpot", 0) >= 1),
    ("crash_10x", "📈 Crash King", "Cash out at 10x+ on Crash", 250000,
     lambda a: a.get("stats", {}).get("crash_10x", 0) >= 1),
]
DAILY_REWARDS = [1000, 2500, 5000, 10000, 25000, 50000, 250000]
PRESTIGE_PRICE = 10000000000  # $10 billion per prestige
PROFILE_FRAMES = {
    "gold": "0 0 0 3px #d9a521, 0 0 18px #d9a521",
    "emo": "0 0 0 3px #7b2ff7, 0 0 18px #7b2ff7",
    "blood": "0 0 0 3px #a4262c, 0 0 18px #a4262c",
    "toxic": "0 0 0 3px #39ff14, 0 0 18px #39ff14",
    "ice": "0 0 0 3px #00d4ff, 0 0 18px #00d4ff",
    "none": "none",
}
CARD_BACKS = ["classic", "black-gold", "emo-purple", "blood-red"]


def player_level(account):
    return int((int(account.get("xp") or 0) / 100) ** 0.5) + 1


def award_xp(state, username, amount):
    account = state["accounts"].get(username)
    if not account:
        return
    before = player_level(account)
    account["xp"] = int(account.get("xp") or 0) + amount
    if player_level(account) > before:
        bonus = player_level(account) * 1000
        account["balance"] = round(account["balance"] + bonus, 2)
        state["messages"].append({
            "sender": "ADMIN", "recipient": username,
            "message": f"⬆️ LEVEL UP! You are now level "
                       f"{player_level(account)} (+{money(bonus)} bonus)",
            "ts": time.time(),
        })


def bump_stat(state, username, key, amount=1):
    account = state["accounts"].get(username)
    if not account:
        return
    stats = account.setdefault("stats", {})
    stats[key] = int(stats.get(key) or 0) + amount
    check_achievements(state, username)


def check_achievements(state, username):
    account = state["accounts"].get(username)
    if not account:
        return
    earned = account.setdefault("achievements", [])
    for ach_id, name, _desc, reward, test in ACHIEVEMENTS:
        if ach_id not in earned and test(account):
            earned.append(ach_id)
            account["balance"] = round(account["balance"] + reward, 2)
            state["messages"].append({
                "sender": "ADMIN", "recipient": username,
                "message": f"🏆 Achievement unlocked: {name} "
                           f"(+{money(reward)})",
                "ts": time.time(),
            })


def payout_boost(account):
    """Prestige stacks +100% payouts per level."""
    return 1 + int(account.get("prestige") or 0)


def record_result(state, username, outcome):
    """Win streaks: win +1, loss resets, push keeps the streak."""
    account = state["accounts"].get(username)
    if not account:
        return 0
    bump_stat(state, username, "games")
    if outcome == "win":
        bump_stat(state, username, "wins")
        award_xp(state, username, 25)
    elif outcome == "loss":
        award_xp(state, username, 5)
    if outcome == "win":
        state["community_wins"] = int(state.get("community_wins") or 0) + 1
        if (
            state["community_wins"] >= COMMUNITY_MILESTONE_WINS
            and not state.get("milestone_claimed")
        ):
            state["milestone_claimed"] = True
            for other in state["accounts"].values():
                other["free_lootboxes"] = (
                    int(other.get("free_lootboxes") or 0) + 1
                )
            state["messages"].append({
                "sender": "ADMIN",
                "recipient": username,
                "message": (
                    f"🏆 COMMUNITY MILESTONE REACHED! "
                    f"{COMMUNITY_MILESTONE_WINS} wins — everyone got "
                    "a free lootbox spin! 🎁"
                ),
                "read": False,
                "date": str(date.today()),
            })
        account["win_streak"] = int(account.get("win_streak") or 0) + 1
        account["best_win_streak"] = max(
            int(account.get("best_win_streak") or 0), account["win_streak"]
        )
    elif outcome == "loss":
        account["win_streak"] = 0
    return int(account.get("win_streak") or 0)


def force_win_on(state, username):
    account = state["accounts"].get(username)
    return bool(account and account.get("force_win"))


def settle_game(state, username):
    """Dealer plays (unless frozen) and the hand is paid out."""
    account = state["accounts"][username]
    game = state["games"][username]
    notes = game.setdefault("notes", [])
    player_total = hand_value(game["player"])

    if player_total > 21 and not force_win_on(state, username):
        game["result"] = "You busted! You lose."
        record_result(state, username, "loss")
        apply_vip_loss_refund(account, game["bet"], notes)
    else:
        if game["flags"].get("dealer_freeze"):
            notes.append("Dealer Freeze activated — dealer stands.")
        else:
            while hand_value(game["dealer"]) < 17 and game["deck"]:
                game["dealer"].append(game["deck"].pop())
        dealer_total = hand_value(game["dealer"])
        bet = game["bet"]
        forced = force_win_on(state, username) and not (
            dealer_total > 21 or player_total > dealer_total
        ) and player_total != dealer_total or (
            force_win_on(state, username) and player_total > 21
        )
        if forced:
            notes.append("👑 FORCE WIN activated!")
        if forced or dealer_total > 21 or player_total > dealer_total:
            multiplier = 1
            if account.get("godly"):
                multiplier = GODLY_PAYOUT_MULTIPLIER / WIN_PROFIT_MULTIPLIER \
                * payout_boost(account)
            elif account.get("vip"):
                multiplier *= 2
            if time.time() < float(state.get("abuse_10x_until") or 0):
                multiplier *= 10
            if time.time() < float(state.get("abuse_free_until") or 0):
                multiplier *= 50000
            if not account.get("godly"):
                if game["flags"].get("double_profit"):
                    multiplier *= 2
                if game["flags"].get("royal_double"):
                    multiplier *= 3
                if account.get("vip") and \
                        date.today().weekday() == VIP_EVENT_WEEKDAY:
                    multiplier *= VIP_EVENT_MULTIPLIER
            is_blackjack = len(game["player"]) == 2 and player_total == 21
            streak = record_result(state, username, "win")
            if streak >= 2:
                notes.append(f"🔥 Win streak: {streak}!")
            profit = bet * (BLACKJACK_PROFIT_MULTIPLIER if is_blackjack
                            else WIN_PROFIT_MULTIPLIER) * multiplier
            account["balance"] += bet + profit
            if maybe_award_pirate_token(state, username):
                notes.append(
                    "🏴‍☠️ PIRATE TOKEN dropped! Cash it in on your "
                    "dashboard for $50,000 — or give the $50,000 to a friend."
                )
            game["result"] = (
                f"{'BLACKJACK! ' if is_blackjack else ''}YOU WIN! "
                f"Profit: {money(profit)}"
                + (f" ({multiplier}x multiplier)" if multiplier > 1 else "")
            )
        elif player_total == dealer_total:
            account["balance"] += bet
            record_result(state, username, "push")
            game["result"] = "PUSH! Your bet was returned."
        else:
            game["result"] = "Dealer wins!"
            record_result(state, username, "loss")
            apply_vip_loss_refund(account, bet, notes)

    game["phase"] = "done"
    game["player_total"] = hand_value(game["player"])
    game["dealer_total"] = hand_value(game["dealer"])


def try_bust_save(state, username):
    """Mirror the original bust-save order. Returns True if saved."""
    account = state["accounts"][username]
    game = state["games"][username]
    notes = game.setdefault("notes", [])
    if hand_value(game["player"]) <= 21:
        return False
    today = str(date.today())
    saved = False
    if account.get("vip") and account.get("vip_daily_save_date") != today:
        account["vip_daily_save_date"] = today
        saved = True
        notes.append("VIP daily Lucky Save activated!")
    elif game["flags"].get("royal_rescue") and account["inventory"].get("royal_rescue", 0) > 0:
        account["inventory"]["royal_rescue"] -= 1
        saved = True
        notes.append("Royal Rescue activated!")
    elif game["flags"].get("lucky_save") and account["inventory"].get("lucky_save", 0) > 0:
        account["inventory"]["lucky_save"] -= 1
        saved = True
        notes.append("Lucky Save power-up activated!")
    if saved and game["player"]:
        game["player"].pop()
        notes.append("Your last card was removed.")
    return saved



# =====================================================
# FRIENDS + 3 CARD POKER
# =====================================================

POKER_MAX_PLAYERS = 6
POKER_MIN_ANTE = 1
PAIR_PLUS_ODDS = {5: 100, 4: 50, 3: 20, 2: 10, 1: 5}  # by hand category
ANTE_BONUS_ODDS = {5: 25, 4: 15, 3: 5}


class PokerError(Exception):
    pass


def assign_friend_codes(state):
    """Every account gets a unique 4-digit friend code."""
    used = set()
    for account in state["accounts"].values():
        code = str(account.get("friend_code") or "")
        if len(code) == 4 and code.isdigit() and code not in used:
            used.add(code)
        else:
            account["friend_code"] = ""
    for account in state["accounts"].values():
        if not account["friend_code"]:
            for _ in range(200):
                code = f"{secrets.randbelow(10000):04d}"
                if code not in used:
                    break
            account["friend_code"] = code
            used.add(code)


def find_by_friend_code(state, code):
    code = (code or "").strip()
    for username, account in state["accounts"].items():
        if account.get("friend_code") == code:
            return username
    return None


def presence_status(account):
    """Manual status wins; auto follows recent activity."""
    manual = (account or {}).get("presence", "auto")
    if manual in ("online", "idle", "offline"):
        return manual
    ago = time.time() - float((account or {}).get("last_seen") or 0)
    if ago < 90:
        return "online"
    if ago < 900:
        return "idle"
    return "offline"


def is_online(account):
    return presence_status(account) in ("online", "idle")


def last_online_text(account):
    status = presence_status(account)
    if status == "online":
        return "🟢 Online"
    if status == "idle":
        return "🟡 Idle"
    if (account or {}).get("presence") == "offline":
        return "⚪ Offline"
    seen = float(account.get("last_seen") or 0)
    if not seen:
        return "never seen online"
    ago = time.time() - seen
    if ago < 90:
        return "online now"
    if ago < 3600:
        return f"last online {max(1, int(ago // 60))}m ago"
    if ago < 86400:
        return f"last online {int(ago // 3600)}h ago"
    days = int(ago // 86400)
    return f"last online {days}d ago"


def rank_value(rank):
    return {"J": 11, "Q": 12, "K": 13, "A": 14}.get(rank, None) or int(rank)


def rank_label(value):
    return {11: "Jack", 12: "Queen", 13: "King", 14: "Ace"}.get(value, str(value))


def evaluate_poker_hand(hand):
    """Returns (score_tuple, category, name). Higher score wins."""
    values = sorted((rank_value(card[0]) for card in hand), reverse=True)
    flush = len({card[1] for card in hand}) == 1
    unique = sorted(set(values), reverse=True)
    straight_high = None
    if len(unique) == 3:
        if unique[0] - unique[2] == 2:
            straight_high = unique[0]
        elif unique == [14, 3, 2]:
            straight_high = 3  # A-2-3 is the lowest straight
    counts = sorted(
        ((values.count(v), v) for v in unique), reverse=True
    )
    if straight_high and flush:
        category, tiebreak = 5, (straight_high,)
        name = "Straight flush"
    elif counts[0][0] == 3:
        category, tiebreak = 4, (counts[0][1],)
        name = f"Three {rank_label(counts[0][1])}s"
    elif straight_high:
        category, tiebreak = 3, (straight_high,)
        name = (
            "Straight, Ace-2-3"
            if straight_high == 3
            else f"Straight, {rank_label(straight_high)} high"
        )
    elif flush:
        category, tiebreak = 2, tuple(values)
        name = f"Flush, {rank_label(values[0])} high"
    elif counts[0][0] == 2:
        category = 1
        tiebreak = (counts[0][1], counts[1][1])
        name = f"Pair of {rank_label(counts[0][1])}s"
    else:
        category, tiebreak = 0, tuple(values)
        name = f"{rank_label(values[0])} high"
    return (category, tiebreak), category, name


def dealer_qualifies(hand):
    _score, category, _name = evaluate_poker_hand(hand)
    if category >= 1:
        return True
    return max(rank_value(card[0]) for card in hand) >= 12


def table_log(table, message):
    table.setdefault("log", []).append(message)
    table["log"] = table["log"][-25:]
    table["updated"] = time.time()


def table_pot(table):
    return round(
        sum(
            bet.get("ante", 0) + bet.get("play", 0)
            for bet in table.get("bets", {}).values()
        ),
        2,
    )


def refund_unsettled(state, table):
    """Return all escrowed bets (table closing / player cleanup)."""
    total = 0
    if table.get("phase") in ("betting", "deciding", "playing"):
        for username, bet in table.get("bets", {}).items():
            account = state["accounts"].get(username)
            if account:
                amount = (
                    bet.get("ante", 0)
                    + bet.get("pair_plus", 0)
                    + bet.get("play", 0)
                )
                account["balance"] = round(account["balance"] + amount, 2)
                total += amount
    return total


def shutdown_refunds(state):
    """Server going down: refund everyone mid-game, right now."""
    refunded_players = 0
    refunded_total = 0
    for table in list(state.get("tables", {}).values()):
        if table.get("phase") in ("betting", "deciding", "playing",
                                   "confirm"):
            refunded_total += refund_unsettled(state, table)
            refunded_players += len(table.get("bets", {}))
            table["bets"] = {}
            table["confirmations"] = []
            table["phase"] = "lobby"
            table_log(
                table,
                "🛠️ Server shutting down — all bets refunded.",
            )
    for username, game in list(state.get("games", {}).items()):
        account = state["accounts"].get(username)
        if account and game and game.get("phase") == "player":
            bet = float(game.get("bet") or 0)
            if bet > 0:
                account["balance"] = round(account["balance"] + bet, 2)
                refunded_total += bet
                refunded_players += 1
            state["games"].pop(username, None)
    return refunded_players, refunded_total


def deal_poker_round(state, table):
    deck = create_deck()
    for username in table["bets"]:
        table["bets"][username]["hand"] = [deck.pop(), deck.pop(), deck.pop()]
    table["dealer_hand"] = (
        [deck.pop(), deck.pop(), deck.pop()] if table["mode"] == "dealer" else []
    )
    table["phase"] = "deciding"
    table_log(table, "Cards dealt — Play or Fold!")


def maybe_deal(state, table):
    if table["phase"] != "betting" or not table["players"]:
        return
    if all(username in table["bets"] for username in table["players"]):
        if table["mode"] == "pot" and len(table["bets"]) < 2:
            return
        if table["mode"] == "blackjack":
            deal_blackjack_round(state, table)
        else:
            deal_poker_round(state, table)


def maybe_showdown(state, table):
    if table["phase"] != "deciding" or not table["bets"]:
        return
    if all(bet.get("decided") for bet in table["bets"].values()):
        settle_poker_table(state, table)


def settle_poker_table(state, table):
    bets = table["bets"]
    # Pair Plus side bet pays on the hand itself, even if the player folded.
    for username, bet in bets.items():
        account = state["accounts"].get(username)
        _score, category, name = evaluate_poker_hand(bet["hand"])
        bet["hand_name"] = name
        bet["payout"] = 0
        if account and bet.get("pair_plus", 0) > 0:
            odds = PAIR_PLUS_ODDS.get(category, 0)
            if account.get("godly") and odds:
                odds = GODLY_PAYOUT_MULTIPLIER
            if odds:
                credit = round(bet["pair_plus"] * (1 + odds), 2)
                account["balance"] = round(account["balance"] + credit, 2)
                bet["payout"] = round(bet["payout"] + credit, 2)
                bet["pair_plus_result"] = f"Pair Plus won {money(credit)} ({odds}:1)"
            else:
                bet["pair_plus_result"] = "Pair Plus lost"

    if table["mode"] == "dealer":
        dealer_hand = table["dealer_hand"]
        dealer_score, _cat, dealer_name = evaluate_poker_hand(dealer_hand)
        table["dealer_hand_name"] = dealer_name
        qualifies = dealer_qualifies(dealer_hand)
        for username, bet in bets.items():
            account = state["accounts"].get(username)
            if not account:
                continue
            if bet.get("folded"):
                bet["result"] = f"Folded — lost ante {money(bet['ante'])}"
                continue
            score, category, _name = evaluate_poker_hand(bet["hand"])
            credit = 0
            notes = []
            bonus_odds = ANTE_BONUS_ODDS.get(category, 0)
            if bonus_odds:
                bonus = round(bet["ante"] * bonus_odds, 2)
                credit += bonus
                notes.append(f"Ante bonus {money(bonus)} ({bonus_odds}:1)")
            wagered = bet["ante"] + bet.get("play", 0)
            win_mult = (
                GODLY_PAYOUT_MULTIPLIER * payout_boost(account)
                if account.get("godly") else WIN_PROFIT_MULTIPLIER
            )
            if force_win_on(state, username) and score <= dealer_score \
                    and qualifies:
                credit += wagered * (1 + win_mult)
                notes.append("👑 FORCE WIN — beat the dealer!")
            elif not qualifies:
                credit += bet["ante"] * (1 + win_mult) \
                    + bet.get("play", 0)
                notes.append(
                    "Dealer didn't qualify — ante pays "
                    f"{win_mult}x, play pushes"
                )
            elif score > dealer_score:
                credit += wagered * (1 + win_mult)
                notes.append("Beat the dealer!")
            elif score == dealer_score:
                credit += bet["ante"] + bet.get("play", 0)
                notes.append("Tie — bets returned")
            else:
                notes.append("Dealer wins")
            credit = round(credit, 2)
            account["balance"] = round(account["balance"] + credit, 2)
            bet["payout"] = round(bet["payout"] + credit, 2)
            bet["result"] = "; ".join(notes)
        table_log(
            table,
            f"Showdown! Dealer: {dealer_name}"
            + ("" if qualifies else " (didn't qualify)"),
        )
    else:  # pot mode — best played hand wins the whole pot
        pot = table_pot(table)
        contenders = {
            username: bet
            for username, bet in bets.items()
            if not bet.get("folded") and username in state["accounts"]
        }
        if not contenders:
            for username, bet in bets.items():
                account = state["accounts"].get(username)
                if account:
                    account["balance"] = round(
                        account["balance"] + bet["ante"], 2
                    )
                    bet["payout"] = round(bet["payout"] + bet["ante"], 2)
                bet["result"] = "Everyone folded — ante returned"
            table_log(table, "Everyone folded — antes returned.")
        else:
            scored = {
                username: evaluate_poker_hand(bet["hand"])[0]
                for username, bet in contenders.items()
            }
            forced = [u for u in contenders if force_win_on(state, u)]
            if forced:
                winners = forced[:1]
                table_log(table, f"👑 FORCE WIN — {winners[0]} takes the pot!")
            else:
                best = max(scored.values())
                winners = [u for u, s in scored.items() if s == best]
            boosted_pot = round(pot * (1 + POT_HOUSE_BONUS), 2)
            share = round(boosted_pot / len(winners), 2)
            remainder = round(boosted_pot - share * len(winners), 2)
            for index, username in enumerate(winners):
                credit = share + (remainder if index == 0 else 0)
                account = state["accounts"][username]
                account["balance"] = round(account["balance"] + credit, 2)
                bets[username]["payout"] = round(
                    bets[username]["payout"] + credit, 2
                )
                bets[username]["result"] = (
                    f"🏆 Won the pot: {money(credit)} "
                    f"(incl. house bonus) "
                    f"with {bets[username]['hand_name']}"
                )
            for username, bet in bets.items():
                if username not in winners:
                    bet["result"] = (
                        "Folded" if bet.get("folded") else "Lost to a better hand"
                    )
            table_log(
                table,
                "Showdown! "
                + ", ".join(winners)
                + f" won {money(pot)} with {bets[winners[0]]['hand_name']}",
            )
    for username, bet in bets.items():
        wagered = bet.get("ante", 0) + bet.get("pair_plus", 0) + bet.get("play", 0)
        outcome = (
            "win" if bet.get("payout", 0) > wagered
            else "loss" if bet.get("payout", 0) < wagered
            else "push"
        )
        streak = record_result(state, username, outcome)
        if outcome == "win" and streak >= 2:
            bet["result"] = bet.get("result", "") + f" 🔥 Win streak: {streak}!"
        if bet.get("payout", 0) > wagered and maybe_award_pirate_token(
            state, username
        ):
            bet["result"] = (
                bet.get("result", "")
                + " 🏴‍☠️ PIRATE TOKEN dropped! Cash it in on your "
                "dashboard for $50,000 — or give it to a friend."
            )
            table_log(table, f"🏴‍☠️ {username} got a PIRATE TOKEN!")
    table["phase"] = "showdown"
    table["updated"] = time.time()


def deal_blackjack_round(state, table):
    deck = create_deck()
    table["deck"] = deck
    for bet in table["bets"].values():
        bet["hand"] = [deck.pop(), deck.pop()]
        bet["actions"] = 0
        bet["decided"] = hand_value(bet["hand"]) == 21
    table["dealer_hand"] = [deck.pop(), deck.pop()]
    table["phase"] = "playing"
    table_log(table, "Cards dealt — Hit, Stand or Double!")
    if hand_value(table["dealer_hand"]) == 21:
        table_log(table, "Dealer has blackjack!")
        settle_blackjack_table(state, table)


def maybe_finish_blackjack(state, table):
    if table["phase"] != "playing" or not table["bets"]:
        return
    if all(bet.get("decided") for bet in table["bets"].values()):
        settle_blackjack_table(state, table)


def settle_blackjack_table(state, table):
    deck = table.get("deck") or []
    while hand_value(table["dealer_hand"]) < 17 and deck:
        table["dealer_hand"].append(deck.pop())
    dealer_total = hand_value(table["dealer_hand"])
    table["dealer_hand_name"] = f"Dealer total: {dealer_total}"
    for username, bet in table["bets"].items():
        account = state["accounts"].get(username)
        if not account:
            continue
        total = hand_value(bet["hand"])
        wagered = bet.get("ante", 0) + bet.get("play", 0)
        bet["hand_name"] = f"Total: {total}"
        bet["payout"] = 0
        multiplier = 1
        if account.get("godly"):
            multiplier = GODLY_PAYOUT_MULTIPLIER / WIN_PROFIT_MULTIPLIER \
                * payout_boost(account)
        elif account.get("vip"):
            multiplier *= 2
            if date.today().weekday() == VIP_EVENT_WEEKDAY:
                multiplier *= VIP_EVENT_MULTIPLIER
        is_blackjack = len(bet["hand"]) == 2 and total == 21
        forced = force_win_on(state, username) and not (
            total <= 21 and (dealer_total > 21 or total > dealer_total)
        )
        if forced:
            profit = wagered * WIN_PROFIT_MULTIPLIER * multiplier
            credit = round(wagered + profit, 2)
            account["balance"] = round(account["balance"] + credit, 2)
            bet["payout"] = credit
            bet["result"] = f"👑 FORCE WIN! Won {money(profit)} profit"
        elif total > 21:
            bet["result"] = f"Busted with {total} — lost {money(wagered)}"
            notes = []
            apply_vip_loss_refund(account, wagered, notes)
            if notes:
                bet["result"] += "; " + "; ".join(notes)
        elif dealer_total > 21 or total > dealer_total:
            profit = wagered * (BLACKJACK_PROFIT_MULTIPLIER if is_blackjack
                                else WIN_PROFIT_MULTIPLIER) * multiplier
            credit = round(wagered + profit, 2)
            account["balance"] = round(account["balance"] + credit, 2)
            bet["payout"] = credit
            bet["result"] = (
                f"{'BLACKJACK! ' if is_blackjack else ''}Won "
                f"{money(profit)} profit"
                + (f" ({multiplier}x VIP multiplier)" if multiplier > 1 else "")
            )
        elif total == dealer_total:
            account["balance"] = round(account["balance"] + wagered, 2)
            bet["payout"] = wagered
            bet["result"] = "Push — bet returned"
        else:
            bet["result"] = f"Dealer wins — lost {money(wagered)}"
            notes = []
            apply_vip_loss_refund(account, wagered, notes)
            if notes:
                bet["result"] += "; " + "; ".join(notes)
        outcome = (
            "win" if bet["payout"] > wagered
            else "loss" if bet["payout"] < wagered
            else "push"
        )
        streak = record_result(state, username, outcome)
        if outcome == "win" and streak >= 2:
            bet["result"] += f" 🔥 Win streak: {streak}!"
        if bet["payout"] > wagered and maybe_award_pirate_token(
            state, username
        ):
            bet["result"] += " 🏴‍☠️ PIRATE TOKEN dropped!"
            table_log(table, f"🏴‍☠️ {username} got a PIRATE TOKEN!")
    table_log(table, f"Showdown! Dealer total: {dealer_total}")
    table["phase"] = "showdown"
    table["updated"] = time.time()


def bot_chat(state, table, username, chance=0.35):
    if random.random() < chance:
        table.setdefault("chat", []).append({
            "sender": username,
            "text": random.choice(BOT_CHAT_LINES),
            "ts": time.time(),
        })
        table["chat"] = table["chat"][-100:]


BOT_BAN_OPENERS = [
    "WHY WAS I BANNED??? I did NOTHING wrong!!",
    "excuse me?? banned for what exactly",
    "okay this is actually ridiculous. unban me",
    "hello?? I was in the middle of a hand. what did I do",
    "I demand to speak to the manager. oh wait. that's you. UNBAN ME",
    "bro I literally just got here and I'm banned??",
]
BOT_BAN_REPLIES_MAD = [
    "ARE YOU SERIOUS RIGHT NOW",
    "this is a power trip and you know it",
    "I'm telling the other bots about this",
    "wow. WOW. okay. see how it is",
    "I had a win streak going and you RUINED it",
    "fine. FINE. I'll just sit here. banned. forever apparently",
]
BOT_BAN_REPLIES_PLEAD = [
    "please please please I'll be good I promise",
    "I swear I'll never do it again (whatever it was)",
    "look I have a family. a bot family. they need me",
    "can we make a deal? I'll fold more. I'll chat less. anything",
    "I'm sorry okay?? is that what you want to hear",
    "one more chance. that's all I'm asking",
]
BOT_BAN_REPLIES_CALM = [
    "okay but can you at least tell me why",
    "how long is this ban for exactly",
    "I respect the decision but I also hate it",
    "can I at least keep my friend code",
    "the other bots are going to laugh at me",
]
BOT_UNBAN_THANKS = [
    "FINALLY. thank you. I mean it. mostly",
    "I knew you'd come around 😎",
    "freedom!! back to the tables",
    "thank you!! I will be on my best behavior (probably)",
]


def bot_open_ban_ticket(state, bot_name):
    """A banned bot opens a support ticket and argues its case."""
    for ticket in state.setdefault("tickets", []):
        if ticket["username"] == bot_name and ticket["status"] == "open":
            ticket["messages"].append({
                "sender": bot_name,
                "text": "BANNED AGAIN??? we literally just talked about this",
                "ts": time.time(),
            })
            return ticket
    ticket = {
        "id": secrets.token_hex(4),
        "username": bot_name,
        "subject": f"{bot_name} ban appeal",
        "status": "open",
        "created": time.time(),
        "messages": [{
            "sender": bot_name,
            "text": random.choice(BOT_BAN_OPENERS),
            "ts": time.time(),
        }],
    }
    state["tickets"].append(ticket)
    return ticket


def bot_ticket_reply(state, ticket, admin_text):
    bot_name = ticket["username"]
    account = state["accounts"].get(bot_name, {})
    if not account.get("bot"):
        return
    text = admin_text.lower()
    if any(word in text for word in ("no", "stay", "never", "because",
                                      "cheat", "spam", "rule")):
        pool = BOT_BAN_REPLIES_MAD + BOT_BAN_REPLIES_PLEAD
    elif any(word in text for word in ("maybe", "sorry", "apolog",
                                        "chance", "soon", "wait")):
        pool = BOT_BAN_REPLIES_PLEAD + BOT_BAN_REPLIES_CALM
    else:
        pool = (BOT_BAN_REPLIES_MAD + BOT_BAN_REPLIES_PLEAD
                + BOT_BAN_REPLIES_CALM)
    ticket["messages"].append({
        "sender": bot_name,
        "text": random.choice(pool),
        "ts": time.time(),
    })
    account["last_seen"] = time.time()


def process_bots(state, table):
    """Let AI bots act at a table: join, bet, decide, hit/stand, confirm."""
    for _ in range(30):
        acted = False
        phase = table.get("phase")
        # Invited bots join the table.
        for name in list(table.get("invited", [])):
            account = state["accounts"].get(name, {})
            if account.get("bot") and not account.get("banned") \
                    and name not in table["players"] \
                    and phase in ("lobby", "showdown"):
                table["players"].append(name)
                table["invited"].remove(name)
                account["last_seen"] = time.time()
                table_log(table, f"{name} joined the table")
                bot_chat(state, table, name, chance=0.6)
                acted = True
        for name in list(table["players"]):
            account = state["accounts"].get(name, {})
            if not account.get("bot"):
                continue
            account["last_seen"] = time.time()
            bet = table.get("bets", {}).get(name)
            if phase == "betting" and not bet:
                balance = account.get("balance", 0)
                if balance < 2:
                    account["balance"] = 5000
                    balance = 5000
                ante = min(
                    random.choice([10, 25, 50, 100, 250]),
                    max(1, int(balance // 4)),
                )
                pair_plus = (
                    random.choice([0, 0, 0, 10, 25])
                    if table["mode"] != "blackjack" else 0
                )
                pair_plus = min(pair_plus, max(0, balance - ante))
                account["balance"] = round(balance - ante - pair_plus, 2)
                table["bets"][name] = {
                    "ante": ante, "pair_plus": pair_plus, "play": 0,
                    "folded": False, "decided": False, "hand": [],
                    "hand_name": "", "result": "", "pair_plus_result": "",
                    "payout": 0,
                }
                table_log(table, f"{name} bet {money(ante)}")
                acted = True
                maybe_deal(state, table)
                break
            if phase == "deciding" and bet and not bet.get("decided"):
                _score, category, _label = evaluate_poker_hand(bet["hand"])
                high = max(rank_value(card[0]) for card in bet["hand"])
                plays = category >= 1 or high >= 13 or random.random() < 0.25
                if plays and account.get("balance", 0) >= bet["ante"]:
                    account["balance"] = round(
                        account["balance"] - bet["ante"], 2
                    )
                    bet["play"] = bet["ante"]
                    table_log(table, f"{name} plays")
                else:
                    bet["folded"] = True
                    table_log(table, f"{name} folds")
                bet["decided"] = True
                acted = True
                maybe_showdown(state, table)
                break
            if phase == "playing" and bet and not bet.get("decided"):
                total = hand_value(bet["hand"])
                deck = table.setdefault("deck", [])
                if total == 11 and bet.get("actions", 0) == 0 \
                        and account.get("balance", 0) >= bet["ante"] \
                        and random.random() < 0.7:
                    account["balance"] = round(
                        account["balance"] - bet["ante"], 2
                    )
                    bet["play"] = bet["ante"]
                    if deck:
                        bet["hand"].append(deck.pop())
                    bet["decided"] = True
                    table_log(
                        table, f"{name} doubles ({hand_value(bet['hand'])})"
                    )
                elif total < 17:
                    if deck:
                        bet["hand"].append(deck.pop())
                    bet["actions"] = bet.get("actions", 0) + 1
                    if hand_value(bet["hand"]) >= 21:
                        bet["decided"] = True
                    table_log(
                        table, f"{name} hits ({hand_value(bet['hand'])})"
                    )
                else:
                    bet["decided"] = True
                    table_log(table, f"{name} stands on {total}")
                acted = True
                maybe_finish_blackjack(state, table)
                break
            if phase == "confirm" and table["mode"] == "final" \
                    and name not in table.get("confirmations", []):
                # Reuse the human confirm logic by simulating the action.
                table.setdefault("confirmations", []).append(name)
                table_log(
                    table,
                    f"👑 {name} CONFIRMED — all in with "
                    f"{money(account.get('balance', 0))}!",
                )
                bot_chat(state, table, name, chance=0.8)
                if all(
                    player in table["confirmations"]
                    for player in table["players"]
                ):
                    table["bets"] = {}
                    for player in table["players"]:
                        player_account = state["accounts"][player]
                        stake = round(float(player_account["balance"]), 2)
                        player_account["balance"] = 0
                        table["bets"][player] = {
                            "ante": stake, "pair_plus": 0, "play": 0,
                            "folded": False, "decided": True, "hand": [],
                            "hand_name": "", "result": "",
                            "pair_plus_result": "", "payout": 0,
                        }
                    deck = create_deck()
                    for player in table["players"]:
                        table["bets"][player]["hand"] = [
                            deck.pop(), deck.pop(), deck.pop()
                        ]
                    settle_poker_table(state, table)
                acted = True
                break
        if not acted:
            break


def new_poker_table(state, host, mode, invited):
    table_id = secrets.token_hex(4)
    while table_id in state["tables"]:
        table_id = secrets.token_hex(4)
    table = {
        "id": table_id,
        "host": host,
        "mode": mode,
        "phase": "lobby",
        "players": [host],
        "invited": invited,
        "bets": {},
        "dealer_hand": [],
        "dealer_hand_name": "",
        "round": 0,
        "created": time.time(),
        "updated": time.time(),
        "chat": [],
        "confirmations": [],
        "log": [f"{host} created a "
                + {"dealer": "vs Dealer", "pot": "winner-takes-the-pot",
                   "final": "👑 FINAL SHOWDOWN",
                   "blackjack": "Blackjack"}.get(mode, mode)
                + " table"],
    }
    state["tables"][table_id] = table
    return table


def prune_tables(state):
    """Drop tables idle for over 6 hours, refunding unsettled bets."""
    cutoff = time.time() - 6 * 3600
    for table_id in list(state.get("tables", {})):
        table = state["tables"][table_id]
        if float(table.get("updated") or 0) < cutoff:
            refund_unsettled(state, table)
            del state["tables"][table_id]


def cleanup_user_references(state, username):
    """Remove a deleted account from friends lists and tables."""
    for account in state["accounts"].values():
        account["friends"] = [
            name for name in account.get("friends", []) if name != username
        ]
        account["friend_requests"] = [
            name for name in account.get("friend_requests", []) if name != username
        ]
    for table_id in list(state.get("tables", {})):
        table = state["tables"][table_id]
        if table.get("host") == username:
            refund_unsettled(state, table)
            del state["tables"][table_id]
            continue
        table["players"] = [p for p in table["players"] if p != username]
        table["invited"] = [p for p in table["invited"] if p != username]
        if username in table.get("bets", {}):
            bet = table["bets"][username]
            bet["folded"] = True
            bet["decided"] = True
            maybe_showdown(state, table)
            maybe_finish_blackjack(state, table)


def table_view(state, table, me):
    showdown = table["phase"] == "showdown"
    players = []
    seated = list(table["players"])
    for username in table.get("bets", {}):
        if username not in seated:
            seated.append(username)  # folded & left mid-round
    for username in seated:
        account = state["accounts"].get(username, {})
        bet = table.get("bets", {}).get(username)
        bet_view = None
        if bet:
            reveal = (
                showdown or username == me or table["mode"] == "blackjack"
            )
            bet_view = {
                "ante": bet.get("ante", 0),
                "pair_plus": bet.get("pair_plus", 0),
                "play": bet.get("play", 0),
                "folded": bool(bet.get("folded")),
                "decided": bool(bet.get("decided")),
                "hand": bet.get("hand") if reveal else None,
                "hand_name": bet.get("hand_name", "") if reveal else "",
                "hand_total": (
                    hand_value(bet["hand"])
                    if reveal and bet.get("hand") else None
                ),
                "result": bet.get("result", "") if showdown else "",
                "pair_plus_result": (
                    bet.get("pair_plus_result", "") if showdown else ""
                ),
                "payout": bet.get("payout", 0) if showdown else 0,
            }
        players.append({
            "username": username,
            "vip": bool(account.get("vip")),
            "online": is_online(account),
            "is_host": username == table["host"],
            "seated": username in table["players"],
            "balance": account.get("balance", 0),
            "win_streak": int(account.get("win_streak") or 0),
            "bot": bool(account.get("bot")),
            "force_win": bool(account.get("force_win"))
            if username == me else False,
            "confirmed": username in table.get("confirmations", []),
            "bet": bet_view,
        })
    my_account = state["accounts"].get(me, {})
    host_account = state["accounts"].get(table["host"], {})
    inviteable = []
    if me == table["host"] and table["phase"] in ("lobby", "showdown"):
        inviteable = [
            name for name in my_account.get("friends", [])
            if name not in table["players"] and name not in table["invited"]
            and name in state["accounts"]
        ]
    return {
        "id": table["id"],
        "mode": table["mode"],
        "phase": table["phase"],
        "host": table["host"],
        "round": table.get("round", 0),
        "pot": table_pot(table),
        "players": players,
        "invited": table.get("invited", []),
        "dealer_hand": (
            table.get("dealer_hand") if showdown
            else [table["dealer_hand"][0], None]
            if table["mode"] == "blackjack" and table.get("dealer_hand")
            else None
        ),
        "dealer_hand_name": table.get("dealer_hand_name", "") if showdown else "",
        "log": table.get("log", [])[-12:],
        "chat": table.get("chat", [])[-50:],
        "confirmations": table.get("confirmations", []),
        "me": me,
        "my_balance": my_account.get("balance", 0),
        "am_seated": me in table["players"],
        "am_invited": me in table.get("invited", []),
        "am_host": me == table["host"],
        "inviteable_friends": inviteable,
        "host_online": is_online(host_account),
    }


def read_state():
    """Read-only state for polling endpoints (from the fast cache)."""
    with _STATE_LOCK:
        return _ensure_state_cache()


# =====================================================
# TEMPLATES
# =====================================================
BASE = """
<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{% block title %}Royal Blackjack Casino{% endblock %}</title>
<style>
 :root{--bg:#050505;--bg2:#000000;--gold:#d9a521;--gold2:#ffd76a;
  --ink:#f5ead2;--muted:#b8a888;--card:#141414;--line:#332a14;
  --radius:16px;--shadow:0 10px 34px rgba(0,0,0,.32)}
 *{box-sizing:border-box}
 body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
  background:linear-gradient(180deg,#000 0%,#171106 340px,#050505 100%);
  color:#f5f0dc;margin:0;padding-bottom:118px;line-height:1.45}
 a{color:var(--gold2);font-weight:600}
 header{position:sticky;top:0;z-index:30;background:rgba(0,0,0,.94);
  backdrop-filter:blur(8px);border-bottom:1px solid rgba(255,215,106,.22);
  padding:10px 18px;display:flex;gap:14px;flex-wrap:wrap;align-items:center}
 header a{color:var(--gold2);text-decoration:none;font-weight:600;font-size:15px}
 header a:hover{color:#fff}
 header .brand{font-size:19px;color:#fff;font-weight:800;letter-spacing:.2px}
 nav{display:flex;gap:16px;flex-wrap:wrap;align-items:center;margin-left:auto}
 nav form{display:inline;margin:0}
 nav button{padding:7px 13px;font-size:14px}
 #online-counter{background:#1c1608;border:1px solid rgba(255,215,106,.25);
  border-radius:999px;padding:5px 12px;font-weight:700;font-size:13px;color:#eafff3}
 details.more{position:relative}
 details.more summary{color:var(--gold2);font-weight:600;cursor:pointer;
  list-style:none;font-size:15px}
 details.more summary::-webkit-details-marker{display:none}
 details.more .menu{position:absolute;right:0;top:calc(100% + 10px);background:#171717;border:1px solid #4a3a10;
  border-radius:14px;box-shadow:var(--shadow);padding:8px;min-width:210px;z-index:40}
 details.more .menu a{display:block;color:var(--ink);padding:10px 12px;
  border-radius:9px;font-weight:600}
 details.more .menu-label{padding:10px 14px 2px;font-size:11px;letter-spacing:2px;color:var(--gold);text-transform:uppercase}
 details.more .menu a:hover{background:#2a2100;color:var(--gold2)}
 details.more .menu{max-width:calc(100vw - 24px);max-height:72vh;overflow-y:auto}
 @media (max-width:760px){
  details.more .menu{position:fixed;left:12px;right:12px;top:auto;
   margin-top:10px;min-width:0;width:auto}
  nav{gap:10px;margin-left:0}
  header{padding:10px 12px}
 }
 main{max-width:1020px;margin:26px auto;padding:0 16px 56px}
 h1{font-size:30px;margin:0 0 10px;letter-spacing:-.3px}
 h2{font-size:21px;margin:0 0 12px;letter-spacing:-.2px}
 h3{margin:14px 0 8px}
 p{margin:8px 0}
 .card{background:linear-gradient(180deg,#1a1a1a,#101010);color:var(--ink);border:1px solid #3a2f12;border-radius:var(--radius);
  padding:22px;margin:16px 0;box-shadow:var(--shadow)}
 .card h2:first-child{margin-top:0}
 .flash{background:#2a2100;color:#ffd76a;border:1px solid #8a6508;border-radius:12px;padding:13px 16px;
  margin:12px 0;font-weight:600}
 .error{background:#2a0505;color:#ff8a8a;border:1px solid #a4262c}
 input,select,textarea{padding:11px 13px;border:1px solid #4a3a10;border-radius:10px;
  margin:4px 0 12px;width:100%;font-size:16px;background:#0d0d0d;color:var(--ink)}
 input:focus,select:focus,textarea:focus{outline:2px solid var(--gold);border-color:transparent}
 button,.btn{background:linear-gradient(180deg,#ffd76a,var(--gold));color:#1a1200;border:0;
  border-radius:11px;padding:11px 18px;font-weight:700;cursor:pointer;
  text-decoration:none;display:inline-block;font-size:15px;
  box-shadow:0 3px 10px rgba(184,134,11,.35);transition:transform .08s,filter .15s}
 button:hover,.btn:hover{filter:brightness(1.07)}
 button:active,.btn:active{transform:scale(.98)}
 button.secondary{background:#262626;color:#ffd76a;border:1px solid #8a6508;box-shadow:none}
 button.danger{background:#a4262c;box-shadow:none}
 .row{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
 .hand{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}
 .playing-card{background:#fff;color:#111;border:2px solid #222;border-radius:11px;
  width:64px;height:90px;display:flex;flex-direction:column;align-items:center;
  justify-content:center;font-size:22px;font-weight:800;
  box-shadow:0 4px 12px rgba(0,0,0,.18)}
 .playing-card.red{color:#c1121f}.playing-card.back{background:#7f1d1d;color:var(--gold2)}
 body.cardback-black-gold .playing-card.back{background:linear-gradient(135deg,#000,#2a2100);color:#ffd76a;border-color:#d9a521}
 body.cardback-emo-purple .playing-card.back{background:linear-gradient(135deg,#0d0518,#3a0e5a);color:#c77dff;border-color:#7b2ff7}
 body.cardback-blood-red .playing-card.back{background:linear-gradient(135deg,#120202,#5a0e14);color:#ff8a8a;border-color:#a4262c}
 table{width:100%;border-collapse:collapse}
 th,td{padding:9px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
 th{color:var(--muted);font-size:13px;text-transform:uppercase;letter-spacing:.6px}
 tr:last-child td{border-bottom:0}
 .vip{color:#c1121f;font-weight:800}.muted{color:var(--muted)}
 .big{font-size:30px;font-weight:800;letter-spacing:-.4px}
 label{font-weight:600;font-size:14px}
 .check{width:auto;margin-right:8px}
 /* dashboard */
 .hero{background:linear-gradient(135deg,#000,#2a2100 70%);color:#fff;
  border:1px solid rgba(255,215,106,.35)}
 .hero h1{color:#fff}
 .hero .balance{font-size:46px;font-weight:900;letter-spacing:-1px;color:var(--gold2);
  margin:2px 0 6px}
 .stat-chips{display:flex;gap:9px;flex-wrap:wrap;margin:14px 0}
 .chip{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.22);
  border-radius:999px;padding:6px 13px;font-size:14px;font-weight:600;color:#fff}
 .chip a{color:var(--gold2)}
 .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
  gap:12px;margin-top:16px}
 .tile{background:#1c1c1c;color:var(--ink);border:1px solid #4a3a10;border-radius:14px;padding:18px 14px;
  text-align:center;text-decoration:none;font-weight:800;font-size:16px;
  box-shadow:0 6px 20px rgba(0,0,0,.25);transition:transform .1s}
 .tile:hover{transform:translateY(-2px);color:var(--ink)}
 .tile .icon{display:block;font-size:30px;margin-bottom:6px}
 .tile small{display:block;color:var(--muted);font-weight:600;margin-top:3px}
 .dash-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;align-items:start}
 .dash-grid .card{margin:0}
 @media (max-width:760px){.dash-grid{grid-template-columns:1fr}
  .hero .balance{font-size:38px} main{margin-top:16px}}
 /* music player */
 #music-player{position:fixed;left:0;right:0;bottom:0;background:#101418;color:#f5f0dc;
  border-top:2px solid var(--gold);padding:10px 16px;z-index:40;
  box-shadow:0 -8px 30px rgba(0,0,0,.45)}
 #music-player .mp-row{display:flex;gap:14px;align-items:center;max-width:1020px;
  margin:0 auto;flex-wrap:wrap}
 #mp-toggle{background:var(--gold);border-radius:50%;width:48px;height:48px;
  font-size:19px;padding:0;flex:none}
 .mp-btn{background:#232a31;border-radius:50%;width:38px;height:38px;padding:0;flex:none}
 #mp-info{min-width:150px;flex:1}
 #mp-title{font-weight:800}
 #mp-artist{color:#b9c4bb;font-size:13px}
 #mp-art{width:56px;height:56px;border-radius:9px;object-fit:cover;flex:none;
  box-shadow:0 4px 14px rgba(0,0,0,.5);background:#232a31}
 #mp-art.spinning{animation:artpulse 2s ease-in-out infinite}
 @keyframes artpulse{0%,100%{transform:scale(1)}50%{transform:scale(1.06)}}
 .mp-track img{width:34px;height:34px;border-radius:5px;object-fit:cover;flex:none}
 #mp-progress-wrap{height:6px;background:#2c353d;border-radius:99px;overflow:hidden;
  flex:2;min-width:120px}
 #mp-progress{height:100%;width:0;background:var(--gold2)}
 .eq{display:flex;gap:3px;align-items:flex-end;height:22px}
 .eq span{width:5px;background:var(--gold2);height:5px;border-radius:2px}
 .eq.playing span{animation:eqbounce .7s ease-in-out infinite alternate}
 .eq.playing span:nth-child(2){animation-delay:.15s}
 .eq.playing span:nth-child(3){animation-delay:.3s}
 .eq.playing span:nth-child(4){animation-delay:.45s}
 @keyframes eqbounce{from{height:5px}to{height:22px}}
 #mp-playlist{display:none;max-width:1020px;margin:10px auto 2px;max-height:220px;overflow:auto}
 #mp-playlist.open{display:block}
 .mp-track{display:flex;gap:10px;padding:8px 10px;border-radius:9px;cursor:pointer;align-items:center}
 .mp-track:hover{background:#1c232b}.mp-track.current{background:#2a2110;color:var(--gold2)}
 .saved-account{display:flex;gap:8px;align-items:center;background:#1c1c1c;border-radius:11px;
  padding:12px 14px;margin:8px 0;cursor:pointer;font-weight:700}
 .saved-account:hover{background:#2a2100}
 #music-player.hidden{display:none}
 #mp-show{position:fixed;right:14px;bottom:14px;z-index:41;display:none;
  border-radius:50%;width:52px;height:52px;font-size:22px;padding:0;
  box-shadow:0 8px 24px rgba(0,0,0,.45)}
 #mp-show.show{display:block}
 body.music-hidden{padding-bottom:0}
</style></head><body class="cardback-{{ session.get('card_back', 'classic') }}">
<header><a class="brand" href="{{ url_for('index') }}">♠ Royal Blackjack Casino</a>
<nav>
<span id="online-counter" title="Players online now">🟢 … online</span>
{% if session.get('username') %}
<form method="post" action="{{ url_for('set_presence') }}"
 style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<select name="presence" onchange="this.form.requestSubmit()"
 title="Your status" style="width:auto;padding:6px 8px;font-size:13px">
<option value="auto" {{ 'selected' if session.get('presence','auto') == 'auto' }}>🟢 Auto</option>
<option value="online" {{ 'selected' if session.get('presence') == 'online' }}>🟢 Online</option>
<option value="idle" {{ 'selected' if session.get('presence') == 'idle' }}>🟡 Idle</option>
<option value="offline" {{ 'selected' if session.get('presence') == 'offline' }}>⚪ Offline</option>
</select></form>
{% endif %}
{% if session.get('username') %}
 <a href="{{ url_for('index') }}">Dashboard</a>
 <a href="{{ url_for('blackjack') }}">Blackjack</a>
 <a href="{{ url_for('poker') }}">Card Tables</a>
 <a href="{{ url_for('lootbox') }}">🎁 Lootbox</a>
 <a href="{{ url_for('friends') }}">Friends</a>
 {% if session.get('is_admin') %}<a href="{{ url_for('admin') }}"
  style="background:#ffd76a;color:#000;border-radius:10px;
  padding:6px 12px;font-weight:900">🛠️ Admin</a>{% endif %}
 <details class="more"><summary>More ▾</summary>
  <div class="menu">
   <div class="menu-label">🖤 You</div>
   <a href="{{ url_for('profile') }}">🖤 My Profile</a>
   <div class="menu-label">🎰 Games</div>
   <a href="{{ url_for('slots') }}">🎰 Slots</a>
   <a href="{{ url_for('roulette') }}">🎯 Roulette</a>
   <a href="{{ url_for('crash') }}">📈 Crash</a>
   <a href="{{ url_for('scratch') }}">🎟️ Scratch Cards</a>
   <div class="menu-label">👥 Social &amp; Events</div>
   <a href="{{ url_for('global_chat') }}">💬 Global Chat</a>
   <a href="{{ url_for('tournament') }}">🏆 Tournament</a>
   <a href="{{ url_for('bot_betting') }}">🤖 Bet on Players</a>
   <a href="{{ url_for('mines') }}">💣 Mines</a>
   <a href="{{ url_for('plinko') }}">🔻 Plinko</a>
   <a href="{{ url_for('coinflip') }}">🪙 Coin Flip Duel</a>
   <a href="{{ url_for('dice') }}">🎲 Dice</a>
   <a href="{{ url_for('events') }}">💥 Heist &amp; Boss</a>
   <a href="{{ url_for('clans') }}">🛡️ Clans</a>
   <a href="{{ url_for('market') }}">🏪 Trading Market</a>
   <a href="{{ url_for('pets') }}">🦇 Pets &amp; Season Pass</a>
   <a href="{{ url_for('wheel') }}">🎡 Jackpot Wheel</a>
   <a href="{{ url_for('vbucks') }}">💠 V-Bucks Cards</a>
   <a href="{{ url_for('shop') }}">⚡ Power-Up Shop</a>
   <a href="{{ url_for('messages') }}">✉️ Messages</a>
   <a href="{{ url_for('tickets') }}">🎟️ Tickets</a>
   {% if session.get('is_admin') %}<a href="{{ url_for('admin') }}">🛠️ Admin Panel</a>{% endif %}
  </div>
 </details>
 <form method="post" action="{{ url_for('switch_account') }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <button class="secondary" type="submit" title="Switch account">⇄ Switch</button>
 </form>
 <form method="post" action="{{ url_for('logout') }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <button class="secondary" type="submit">Logout ({{ session['username'] }})</button>
 </form>
{% else %}
 <a href="{{ url_for('login') }}">Login</a>
 <a href="{{ url_for('register') }}">Create account</a>
{% endif %}
</nav></header>
{% if golden %}<div class="flash" style="text-align:center;font-size:18px">
🌟 GOLDEN HOUR — all payouts DOUBLED!</div>{% endif %}
{% if abuse_10x %}<div class="flash" style="text-align:center;font-size:20px">
😈 ADMIN ABUSE — 10x PAYOUTS!</div>{% endif %}
{% if abuse_free %}<div class="flash" style="text-align:center;font-size:22px">
😈 ADMIN ABUSE — EVERYTHING FREE + 50,000x PROFITS!</div>{% endif %}
{% if abuse_surge %}<div class="flash" style="text-align:center;font-size:18px">
😈 ADMIN ABUSE SURGE — 1,000+ players online!</div>{% endif %}
{% if admin_abuse %}
<div class="card" style="text-align:center;border:3px solid #ffd76a;
background:linear-gradient(135deg,#2a2100,#000)">
<h1>😈 ADMIN ABUSE 😈</h1>
<p class="big">The admin is feeling nice…</p>
<p>Claim your free <strong>{{ money(admin_abuse.amount) }}</strong>!
One time only — once you claim it, it's gone.</p>
<form method="post" action="{{ url_for('claim_admin_abuse') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit" style="font-size:20px;padding:16px 34px">
💰 CLAIM {{ money(admin_abuse.amount) }}</button></form>
</div>
{% endif %}
<main>
{% for category, message in get_flashed_messages(with_categories=true) %}
 <div class="flash {{ 'error' if category == 'error' else '' }}">{{ message }}</div>
{% endfor %}
{% block content %}{% endblock %}
</main>
<div id="music-player">
 <div class="mp-row">
  <button id="mp-prev" class="mp-btn" title="Previous">⏮</button>
  <button id="mp-toggle" title="Play / pause">▶</button>
  <button id="mp-next" class="mp-btn" title="Next">⏭</button>
  <img id="mp-art" alt="Album art">
  <div id="mp-info"><div id="mp-title">—</div><div id="mp-artist">—</div></div>
  <div class="eq" id="mp-eq"><span></span><span></span><span></span><span></span></div>
  <div id="mp-progress-wrap"><div id="mp-progress"></div></div>
  <span id="mp-time" style="font-size:13px">0:00</span>
  <button id="mp-list-btn" class="secondary" style="padding:8px 12px">🎸 Playlist</button>
  <button id="mp-hide" class="secondary" style="padding:8px 12px" title="Hide music player">Hide ✕</button>
 </div>
 <div id="mp-playlist"></div>
 <audio id="mp-audio" preload="none"></audio>
</div>
<button id="mp-show" title="Show music player">🎸</button>
<script>
// 🛠️ Real-time server shutdown: if the server goes down while you're
// playing, you get moved to the down screen within a few seconds.
(function(){
  const loggedIn = {{ (session.get('username') is not none)|tojson }};
  const isAdmin = !!{{ session.get('is_admin')|tojson }};
  if (!loggedIn || isAdmin) return;
  setInterval(async () => {
    try {
      const r = await fetch('/server-status.json');
      const d = await r.json();
      if (!d.online) location.reload();
    } catch(e) {}
  }, 4000);
})();
// 🟢 Online player counter
(function(){
  const el = document.getElementById('online-counter');
  async function refresh(){
    try {
      const r = await fetch('/online.json');
      const d = await r.json();
      el.textContent = '🟢 ' + d.online + ' online';
    } catch(e) {}
  }
  refresh();
  setInterval(refresh, 2000);
function fmtMoney(n){return '$'+Number(n).toLocaleString(undefined,
  {minimumFractionDigits:2,maximumFractionDigits:2});}
async function updateLiveStats(){
  const balanceEl=document.getElementById('live-balance');
  const poolEl=document.getElementById('live-pool');
  const mileEl=document.getElementById('live-milestone');
  const barEl=document.getElementById('live-milestone-bar');
  const boardEl=document.getElementById('live-leaderboard');
  if(!balanceEl && !poolEl && !boardEl) return;
  try{
    const r=await fetch('/stats.json'); const d=await r.json();
    if(balanceEl && d.balance!==null && d.balance!==undefined)
      balanceEl.textContent=fmtMoney(d.balance);
    if(poolEl) poolEl.textContent=fmtMoney(d.community_pool);
    if(mileEl) mileEl.textContent=d.community_wins+' / '+
      d.milestone_goal+' community wins';
    if(barEl) barEl.style.width=Math.min(100,
      100*d.community_wins/d.milestone_goal)+'%';
    if(boardEl && d.leaderboard){
      boardEl.innerHTML=d.leaderboard.map((p,i)=>
        '<tr><td>'+(i+1)+'</td><td>'+(p.vip?'👑 ':'')+
        p.name.replace(/[<>&"]/g,'')+'</td><td>'+fmtMoney(p.balance)+
        (p.streak>=2?' 🔥'+p.streak:'')+'</td></tr>').join('');
    }
  }catch(e){}
}
updateLiveStats(); setInterval(updateLiveStats, 2000);
})();
// Remember accounts used on this device (usernames only, never passwords)
// so switching accounts is one tap.
(function(){
  const current = {{ session.get('username')|tojson }};
  if (current) {
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem('casino_accounts') || '[]'); } catch(e) {}
    saved = [current].concat(saved.filter(name => name !== current)).slice(0, 6);
    localStorage.setItem('casino_accounts', JSON.stringify(saved));
  }
})();
// 🎸 Music player (silent until a track gets an audio src in MUSIC_TRACKS)
(function(){
  const TRACKS = {{ music_tracks|tojson }};
  if (!TRACKS.length) return;
  let index = Math.min(
    parseInt(localStorage.getItem('casino_track') || '0', 10) || 0,
    TRACKS.length - 1);
  let playing = false, elapsed = 0, timer = null;
  const audio = document.getElementById('mp-audio');
  const title = document.getElementById('mp-title');
  const artist = document.getElementById('mp-artist');
  const toggle = document.getElementById('mp-toggle');
  const eq = document.getElementById('mp-eq');
  const progress = document.getElementById('mp-progress');
  const timeLabel = document.getElementById('mp-time');
  const playlist = document.getElementById('mp-playlist');
  const artImg = document.getElementById('mp-art');
  function fmt(s){ s = Math.floor(s); return Math.floor(s/60) + ':' + String(s%60).padStart(2,'0'); }
  function renderPlaylist(){
    playlist.innerHTML = TRACKS.map((t, i) =>
      '<div class="mp-track' + (i === index ? ' current' : '') + '" data-i="' + i + '">' +
      (t.art ? '<img src="' + t.art + '" alt="">' : '<span>🎵</span>') +
      '<span><strong>' + t.title + '</strong> — ' + t.artist +
      (t.album ? ' <span style="opacity:.65">(' + t.album + ')</span>' : '') + '</span>' +
      '<span style="margin-left:auto">' + fmt(t.duration) + '</span></div>').join('');
    playlist.querySelectorAll('.mp-track').forEach(el => {
      el.addEventListener('click', () => { load(parseInt(el.dataset.i, 10)); play(); });
    });
  }
  function load(i){
    index = (i + TRACKS.length) % TRACKS.length;
    localStorage.setItem('casino_track', String(index));
    elapsed = 0;
    const t = TRACKS[index];
    title.textContent = t.title;
    artist.textContent = t.artist + (t.album ? ' · ' + t.album : '') +
      (t.src ? '' : ' · 🔇 no audio yet');
    if (t.art) { artImg.src = t.art; artImg.style.display = ''; }
    else { artImg.removeAttribute('src'); artImg.style.display = 'none'; }
    if (t.src) { audio.src = t.src; } else { audio.removeAttribute('src'); }
    progress.style.width = '0%';
    timeLabel.textContent = '0:00 / ' + fmt(t.duration);
    renderPlaylist();
  }
  function tick(){
    elapsed += 1;
    const t = TRACKS[index];
    if (elapsed >= t.duration) { load(index + 1); if (playing) play(); return; }
    progress.style.width = (100 * elapsed / t.duration) + '%';
    timeLabel.textContent = fmt(elapsed) + ' / ' + fmt(t.duration);
  }
  function play(){
    playing = true;
    toggle.textContent = '⏸';
    eq.classList.add('playing');
    artImg.classList.add('spinning');
    if (TRACKS[index].src) audio.play().catch(() => {});
    clearInterval(timer); timer = setInterval(tick, 1000);
    renderPlaylist();
  }
  function pause(){
    playing = false;
    toggle.textContent = '▶';
    eq.classList.remove('playing');
    artImg.classList.remove('spinning');
    audio.pause();
    clearInterval(timer);
    renderPlaylist();
  }
  toggle.addEventListener('click', () => playing ? pause() : play());
  document.getElementById('mp-next').addEventListener('click', () => { load(index + 1); if (playing) play(); });
  document.getElementById('mp-prev').addEventListener('click', () => { load(index - 1); if (playing) play(); });
  document.getElementById('mp-list-btn').addEventListener('click', () => playlist.classList.toggle('open'));
  audio.addEventListener('ended', () => { load(index + 1); play(); });
  load(index);
  // Hide / show the player (remembered on this device)
  const playerBar = document.getElementById('music-player');
  const showBtn = document.getElementById('mp-show');
  function setHidden(hidden){
    playerBar.classList.toggle('hidden', hidden);
    showBtn.classList.toggle('show', hidden);
    document.body.classList.toggle('music-hidden', hidden);
    localStorage.setItem('casino_music_hidden', hidden ? '1' : '0');
    if (hidden && playing) pause();
  }
  document.getElementById('mp-hide').addEventListener('click', () => setHidden(true));
  showBtn.addEventListener('click', () => setHidden(false));
  if (localStorage.getItem('casino_music_hidden') === '1') setHidden(true);
})();
</script>

<script>
// ⚡ No-reload navigation: buttons and links swap the page content in
// place instead of reloading. Music player + header keep running.
(function(){
  let pageTimers = [];
  let navigating = false;
  const bar = document.createElement('div');
  bar.style.cssText = 'position:fixed;top:0;left:0;height:3px;width:0;' +
    'background:#ffd76a;z-index:99;transition:width .25s,opacity .3s;' +
    'opacity:0;pointer-events:none';
  document.body.appendChild(bar);
  function progress(on){
    bar.style.opacity = on ? '1' : '0';
    bar.style.width = on ? '75%' : '100%';
    if (!on) setTimeout(() => { bar.style.width = '0'; }, 320);
  }
  function clearPageTimers(){
    pageTimers.forEach(id => { clearInterval(id); clearTimeout(id); });
    pageTimers = [];
  }
  function runPageScripts(root){
    root.querySelectorAll('script').forEach(old => {
      const code = old.textContent;
      old.remove();
      if (!code.trim()) return;
      const exports = [];
      const re = /function\\s+([A-Za-z_$][\\w$]*)\\s*\\(/g;
      let m;
      while ((m = re.exec(code)) !== null) exports.push(m[1]);
      const tail = exports.map(name =>
        `;try{window.${name}=${name};}catch(e){}`).join('');
      try {
        const fn = new Function(
          'setInterval', 'clearInterval', 'setTimeout', 'clearTimeout',
          code + tail
        );
        fn(
          (cb, ms, ...a) => {
            const id = setInterval(cb, ms, ...a);
            pageTimers.push(id); return id;
          },
          clearInterval,
          (cb, ms, ...a) => {
            const id = setTimeout(cb, ms, ...a);
            pageTimers.push(id); return id;
          },
          clearTimeout
        );
      } catch(e) { console.warn('page script', e); }
    });
  }
  function confettiBurst(){
    const colors = ['#ffd76a','#d9a521','#7b2ff7','#fff','#a4262c'];
    for (let i = 0; i < 90; i++) {
      const el = document.createElement('div');
      const size = 6 + Math.random() * 8;
      el.style.cssText = 'position:fixed;top:-20px;z-index:9999;'
        + 'pointer-events:none;width:' + size + 'px;height:' + size
        + 'px;background:' + colors[i % colors.length]
        + ';left:' + (Math.random() * 100) + 'vw;border-radius:2px;';
      document.body.appendChild(el);
      el.animate([
        {transform: 'translateY(0) rotate(0deg)', opacity: 1},
        {transform: 'translateY(105vh) rotate('
          + (360 + Math.random() * 720) + 'deg)', opacity: 0.7},
      ], {duration: 1800 + Math.random() * 1600,
          easing: 'cubic-bezier(.2,.7,.3,1)'}).onfinish = () => el.remove();
    }
  }
  async function swap(url, options){
    if (navigating) return false;
    navigating = true;
    progress(true);
    try {
      const r = await fetch(url, Object.assign(
        {credentials: 'same-origin',
         headers: {'X-Requested-With': 'fetch'}}, options || {}));
      const type = r.headers.get('content-type') || '';
      if (!type.includes('text/html')) return false;
      const html = await r.text();
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const newMain = doc.querySelector('main');
      const main = document.querySelector('main');
      if (!newMain || !main) return false;
      const keepScroll = options && options.keepScroll;
      const scrollY = window.scrollY;
      clearPageTimers();
      main.innerHTML = newMain.innerHTML;
      // Swap the header too so login/logout/admin state updates
      // (otherwise the top bar still says "Log in" after logging in).
      const newHeader = doc.querySelector('header');
      const header = document.querySelector('header');
      if (newHeader && header) {
        header.innerHTML = newHeader.innerHTML;
      }
      document.title = doc.title;
      const finalUrl = r.url || url;
      if (location.href !== finalUrl) {
        history.pushState({}, '', finalUrl);
      }
      runPageScripts(main);
      if (/YOU WIN|BLACKJACK!|JACKPOT|Won \\$[0-9,]{7,}/.test(main.textContent)) {
        confettiBurst();
      }
      window.scrollTo(0, keepScroll ? scrollY : 0);
      return true;
    } catch(e) {
      return false;
    } finally {
      navigating = false;
      progress(false);
    }
  }
  let lastSubmitButton = null;
  document.addEventListener('click', e => {
    const btn = e.target.closest
      ? e.target.closest('button[type="submit"], input[type="submit"]')
      : null;
    if (btn && btn.form) {
      lastSubmitButton = {
        form: btn.form, name: btn.name, value: btn.value,
        at: Date.now(),
      };
      if (btn.name) {
        // Write the button's action into the form itself so it
        // survives even when the browser drops the submitter.
        btn.form.querySelectorAll('input[data-btn-action]')
          .forEach(el => el.remove());
        const hidden = document.createElement('input');
        hidden.type = 'hidden';
        hidden.name = btn.name;
        hidden.value = btn.value || '';
        hidden.dataset.btnAction = '1';
        btn.form.appendChild(hidden);
      }
    }
  }, true);
  document.addEventListener('submit', async e => {
    const form = e.target;
    if (!form || form.dataset.noAjax !== undefined) return;
    if ((form.method || 'get').toLowerCase() !== 'post') return;
    e.preventDefault();
    let submitter = e.submitter || null;
    if (!submitter && lastSubmitButton &&
        lastSubmitButton.form === form &&
        Date.now() - lastSubmitButton.at < 5000) {
      submitter = lastSubmitButton;
    }
    let data;
    try {
      data = submitter && submitter.tagName
        ? new FormData(form, submitter) : new FormData(form);
    } catch(err) {
      data = new FormData(form);
    }
    if (submitter && submitter.name && !data.has(submitter.name)) {
      // (action written into form above)
      data.append(submitter.name, submitter.value || '');
    }
    if (submitter) submitter.disabled = true;
    const ok = await swap(form.action || location.href, {
      method: 'POST', body: data, keepScroll: true,
    });
    if (!ok) { form.submit(); }
  });
  document.addEventListener('click', async e => {
    const link = e.target.closest ? e.target.closest('a') : null;
    if (!link || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (link.target && link.target !== '_self') return;
    const href = link.getAttribute('href') || '';
    if (!href || href.startsWith('#') || href.startsWith('javascript:')) {
      return;
    }
    let url;
    try { url = new URL(link.href, location.href); } catch(err) { return; }
    if (url.origin !== location.origin) return;
    e.preventDefault();
    const ok = await swap(url.href, {});
    if (!ok) location.href = url.href;
  });
  window.addEventListener('popstate', () => { swap(location.href, {}); });
})();
</script>
</body></html>
"""

CARD_MACRO = """
{% macro playing_card(card) %}
 {% set symbols = {'Hearts':'♥','Diamonds':'♦','Clubs':'♣','Spades':'♠'} %}
 <div class="playing-card {{ 'red' if card[1] in ['Hearts','Diamonds'] else '' }}">
  <div>{{ card[0] }}</div><div>{{ symbols[card[1]] }}</div>
 </div>
{% endmacro %}
"""

TEMPLATES = {
    "base.html": BASE,
    "maintenance.html": """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Server Down — Royal Blackjack Casino</title>
<style>
 body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#0b3d2e;
  color:#f5f0dc;margin:0;display:flex;min-height:100vh;align-items:center;
  justify-content:center}
 .box{background:#fff;color:#17211c;border-radius:16px;padding:36px 30px;
  max-width:440px;margin:20px;text-align:center;box-shadow:0 12px 40px rgba(0,0,0,.4)}
 button{background:#b8860b;color:#fff;border:0;border-radius:9px;
  padding:12px 22px;font-weight:700;cursor:pointer;font-size:16px}
 .online{background:#123f2e;color:#f5f0dc;border-radius:999px;
  padding:5px 14px;font-weight:700;display:inline-block}
</style></head><body>
<div class="box">
 <div style="font-size:56px">🛠️</div>
 <h1>Server is down</h1>
 <p>{{ message }}</p>
 <p><span class="online">🟢 0 online</span></p>
 <p style="color:#5b6b62">You're logged in as <strong>{{ username }}</strong>,
 but the casino is closed right now.</p>
 <form method="post" action="{{ url_for('logout') }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <button type="submit">Logout</button>
 </form>
</div>
</body></html>""",
    "login.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Login</h1>
<div id="saved-accounts"></div>
<form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Username</label><input id="login-username" name="username" required autocomplete="username">
<label>Password</label><input name="password" type="password" required autocomplete="current-password">
<button type="submit">Login</button></form>
<p>No account? <a href="{{ url_for('register') }}">Create one</a> — starting balance $1,000.</p>
<script>
(function(){
  let saved = [];
  try { saved = JSON.parse(localStorage.getItem('casino_accounts') || '[]'); } catch(e) {}
  if (!saved.length) return;
  const box = document.getElementById('saved-accounts');
  const input = document.getElementById('login-username');
  box.innerHTML = '<p class="muted"><strong>Accounts on this device</strong> — tap one, then enter its password:</p>';
  saved.forEach(name => {
    const row = document.createElement('div');
    row.className = 'saved-account';
    row.innerHTML = '<span>👤 ' + name + '</span>' +
      '<span style="margin-left:auto" title="Forget this account">✕</span>';
    row.addEventListener('click', e => {
      if (e.target.textContent === '✕') {
        const next = saved.filter(n => n !== name);
        localStorage.setItem('casino_accounts', JSON.stringify(next));
        row.remove();
        return;
      }
      input.value = name;
      document.querySelector('input[name=password]').focus();
    });
    box.appendChild(row);
  });
  input.value = saved[0];
})();
</script></div>
{% endblock %}""",
    "register.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Create account</h1>
<form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Username</label><input name="username" required autocomplete="username">
<label>Password (at least 6 characters)</label>
<input name="password" type="password" required autocomplete="new-password">
<label>Referral code (optional — you both get $100,000)</label>
<input name="referral" placeholder="friend's 4-digit code">
<button type="submit">Create account</button></form></div>
{% endblock %}""",
    "dashboard.html": """{% extends "base.html" %}{% block content %}
<div class="card hero">
 <div class="row">{{ avatar_html(account, 64)|safe }}
 <h1 style="margin:0">{% if account.vip %}👑 {% endif %}{{ account.display_name or account.username }}
 <a href="{{ url_for('profile') }}" style="font-size:15px">✏️ edit profile</a></h1></div>
 {% if account.bio %}<p style="color:#e8dcc0">{{ account.bio }}</p>{% endif %}
 <div class="balance" id="live-balance">{{ money(account.balance) }}</div>
 <div class="stat-chips">
  <span class="chip">{{ '✨ GODLY' if account.godly else ('👑 VIP' if account.vip else 'Regular member') }}{% if account.admin %} · Admin{% endif %}</span>
  <span class="chip">🔥 {{ account.win_streak or 0 }} win streak (best {{ account.best_win_streak or 0 }})</span>
  <span class="chip">💠 {{ account.vbuck_cards|selectattr('opened','equalto',false)|list|length }} V-Bucks Cards · <a href="{{ url_for('vbucks') }}">open</a></span>
  {% if (account.free_lootboxes or 0) > 0 %}<span class="chip">🎁 {{ account.free_lootboxes }} free lootbox spin{{ 's' if account.free_lootboxes != 1 }}</span>{% endif %}
  <span class="chip">Friend code <strong style="letter-spacing:3px">{{ account.friend_code }}</strong></span>
 </div>
 {% if account.vip_revocation_notice %}<div class="flash">{{ account.vip_revocation_notice }}</div>{% endif %}
 <div class="tiles">
  <a class="tile" href="{{ url_for('blackjack') }}"><span class="icon">♠</span>Blackjack<small>solo vs dealer</small></a>
  <a class="tile" href="{{ url_for('poker') }}"><span class="icon">🃏</span>Card Tables<small>poker + blackjack with friends &amp; bots</small></a>
  <a class="tile" href="{{ url_for('lootbox') }}"><span class="icon">🎁</span>Lootbox<small>win V-Bucks cards</small></a>
  <a class="tile" href="{{ url_for('wheel') }}"><span class="icon">🎡</span>Jackpot Wheel<small>$5,000 spin · $10M+ jackpot</small></a>
  <a class="tile" href="{{ url_for('slots') }}"><span class="icon">🎰</span>Slots<small>🎸🎸🎸 = 5000x</small></a>
  <a class="tile" href="{{ url_for('roulette') }}"><span class="icon">🎯</span>Roulette<small>red, black or number</small></a>
  <a class="tile" href="{{ url_for('crash') }}"><span class="icon">📈</span>Crash<small>cash out before it crashes</small></a>
  <a class="tile" href="{{ url_for('scratch') }}"><span class="icon">🎟️</span>Scratch Cards<small>instant gold foil</small></a>
  <a class="tile" href="{{ url_for('global_chat') }}"><span class="icon">💬</span>Global Chat<small>everyone's here</small></a>
  <a class="tile" href="{{ url_for('tournament') }}"><span class="icon">🏆</span>Tournament<small>1-hour profit race</small></a>
  <a class="tile" href="{{ url_for('mines') }}"><span class="icon">💣</span>Mines<small>avoid the bombs</small></a>
  <a class="tile" href="{{ url_for('plinko') }}"><span class="icon">🔻</span>Plinko<small>drop it in the 1000x</small></a>
  <a class="tile" href="{{ url_for('events') }}"><span class="icon">💥</span>Heist &amp; Boss<small>crack the vault together</small></a>
  <a class="tile" href="{{ url_for('clans') }}"><span class="icon">🛡️</span>Clans<small>clan bank + wars</small></a>
  <a class="tile" href="{{ url_for('friends') }}"><span class="icon">👥</span>Friends<small>codes, bots, last online</small></a>
  <a class="tile" href="{{ url_for('shop') }}"><span class="icon">⚡</span>Power-Up Shop<small>daily deals</small></a>
  <a class="tile" href="{{ url_for('messages') }}"><span class="icon">✉️</span>Messages<small>chat with admin</small></a>
 </div>
</div>
<div class="dash-grid">
<div class="card"><h2>⬆️ Level {{ level }} · {{ account.xp or 0 }} XP</h2>
<p>Win games to earn XP. Leveling up pays a cash bonus.
{% if account.prestige %} · <strong>🌟 Prestige {{ account.prestige }}</strong>
(+{{ account.prestige * 100 }}% payouts){% endif %}</p>
<h3>📅 Daily calendar</h3>
<div class="row">
{% for reward in daily_rewards %}
<span class="chip" style="{{ 'background:#2a2100;border:1px solid #ffd76a' if loop.index0 == account.daily_day % 7 else '' }}">
Day {{ loop.index }}: {{ money(reward) }}</span>
{% endfor %}
</div>
<form method="post" action="{{ url_for('claim_daily') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">📅 Claim today's reward</button></form>
<h3>🏆 Achievements ({{ account.achievements|length }}/{{ achievements|length }})</h3>
{% for ach in achievements %}
<p>{{ '✅' if ach[0] in account.achievements else '⬜' }}
<strong>{{ ach[1] }}</strong> — {{ ach[2] }} · {{ money(ach[3]) }}</p>
{% endfor %}
<h3>🌟 Prestige</h3>
<p>Above GODLY. Each prestige costs {{ money(prestige_price) }} and
adds +100% to all payouts, forever.</p>
<form method="post" action="{{ url_for('buy_prestige') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">🌟 Prestige for {{ money(prestige_price) }}</button>
</form></div>
<div class="card" style="border:2px solid #ffd76a">
<h2>✨ GODLY Rank — {{ money(godly_price) }}</h2>
{% if account.godly %}
<p class="big">✨ You are GODLY</p>
<p>Every win pays <strong>50,000x</strong>. Yes, really.</p>
{% else %}
<p>The rank above VIP. Costs <strong>{{ money(godly_price) }}</strong> and
every win pays <strong>50,000x your bet</strong> — blackjack, poker,
all of it.</p>
<form method="post" action="{{ url_for('buy_godly') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">✨ Become GODLY for {{ money(godly_price) }}</button>
</form>
{% endif %}</div>
<div class="card"><h2>💰 Community Money Pool</h2>
<p class="big" id="live-pool">{{ money(community_pool) }}</p>
{% if community_pool > 0 %}
<p>Free money for the community! Take up to
<strong>{{ money(community_max) }}</strong> per person.
You've taken <strong>{{ money(community_claimed) }}</strong> so far.</p>
{% if community_claimed < community_max %}
<form method="post" action="{{ url_for('community_pool_claim') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Take amount ($)</label>
<input name="amount" type="number" step="0.01" min="0.01"
 max="{{ [community_max - community_claimed, community_pool]|min }}"
 value="{{ [community_max - community_claimed, community_pool]|min }}">
<button type="submit">💰 Take from the pool</button></form>
{% else %}
<p class="muted">You've taken your {{ money(community_max) }} max from
this pool.</p>
{% endif %}
{% else %}
<p class="muted">The pool is empty right now. When an admin fills it,
everyone can take up to {{ money(community_max) }} each.</p>
{% endif %}</div>
<div class="card"><h2>🏴‍☠️ Pirate Token</h2>
<div class="row">
<img src="{{ pirate_token_image }}" alt="Fortnite Pirate Shop Token"
 width="110" height="110" style="border-radius:12px">
<div>
<p class="big">{{ account.pirate_tokens or 0 }} token{{ 's' if (account.pirate_tokens or 0) != 1 }}</p>
<p>Win any game (blackjack or 3 Card Poker) for a <strong>5% chance</strong>
to get a Pirate Token. Each token is worth <strong>{{ money(pirate_token_value) }}</strong> —
cash it in for yourself, or give the {{ money(pirate_token_value) }} to a friend.</p>
{% if (account.pirate_tokens or 0) > 0 %}
<form method="post" action="{{ url_for('pirate_token_redeem') }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="target" value="self">
<button type="submit">Cash in: +{{ money(pirate_token_value) }} for me</button></form>
{% if friends %}
<form method="post" action="{{ url_for('pirate_token_redeem') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Or give {{ money(pirate_token_value) }} to a friend</label>
<select name="target">
{% for friend in friends %}<option value="{{ friend }}">{{ friend }}</option>{% endfor %}
</select>
<button type="submit">Give to friend</button></form>
{% else %}
<p class="muted">Add a friend with their 4-digit code to give them the money instead.</p>
{% endif %}
{% endif %}
</div></div></div>
{% if account.admin %}
<div class="card"><h2>👑 Admin Force Win</h2>
<p>Force Win is <strong>{{ 'ON — you win every game you play' if account.force_win else 'OFF' }}</strong>
(blackjack, 3 Card Poker, Final Showdown — you still have to play, not fold).</p>
<form method="post" action="{{ url_for('admin_force_win') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">{{ 'Turn Force Win OFF' if account.force_win else 'Turn Force Win ON' }}</button>
</form></div>
{% endif %}
<div class="card"><h2>🏆 Launch Weekend Community Milestone</h2>
{% if milestone_claimed %}
<p class="big">🎉 {{ milestone_wins }}/{{ milestone_goal }} wins — MILESTONE REACHED!</p>
<p>Everyone got a free lootbox spin. 🎁 <a href="{{ url_for('lootbox') }}">Open your lootbox</a></p>
{% else %}
<p class="big" id="live-milestone">{{ milestone_wins }} / {{ milestone_goal }} community wins</p>
<div style="background:#333;border-radius:10px;height:22px;overflow:hidden">
<div id="live-milestone-bar" style="background:#b8860b;height:22px;width:{{ (100 * milestone_wins / milestone_goal)|round(1) }}%"></div></div>
<p>When the community hits <strong>{{ milestone_goal }} wins</strong> this launch
weekend, <strong>everyone gets a free lootbox spin</strong>! Every blackjack
and poker win counts.</p>
{% endif %}</div>
<div class="card"><h2>🏦 Loan</h2>
{% if (account.loan_debt or 0) > 0 %}
<p>You owe <strong>{{ money(account.loan_debt) }}</strong>.</p>
<form method="post" action="{{ url_for('loan_repay') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Repay amount ($)</label>
<input name="amount" type="number" step="0.01" min="0.01"
 value="{{ account.loan_debt }}">
<button type="submit">Repay loan</button></form>
{% endif %}
{% if account.balance <= 0 %}
<p>You're broke! Take an emergency loan of <strong>{{ money(loan_amount) }}</strong>
(you'll owe {{ money(loan_amount * (1 + loan_interest)) }} with interest).</p>
<form method="post" action="{{ url_for('loan_take') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">🏦 Take {{ money(loan_amount) }} loan</button></form>
{% elif (account.loan_debt or 0) <= 0 %}
<p class="muted">Loans unlock only when your balance hits $0.</p>
{% endif %}
</div>
<div class="card"><h2>🎟️ Promo code</h2>
<form method="post" action="{{ url_for('promo_redeem') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Enter a promo code</label>
<input name="code" placeholder="e.g. LAUNCHDAY" style="text-transform:uppercase">
<button type="submit">Redeem</button></form></div>
<div class="card"><h2>Your power-ups</h2>
<table><tr><th>Power-up</th><th>Owned</th><th>What it does</th></tr>
{% for item_id, item in powerups.items() %}
<tr><td>{{ item.name }}{% if item.vip_only %} (VIP){% endif %}</td>
<td>{{ account.inventory.get(item_id, 0) }}</td><td>{{ item.description }}</td></tr>
{% endfor %}</table></div>
{% if not account.vip %}
<div class="card"><h2>👑 Royal VIP — {{ money(vip_price) }}</h2>
<ul><li>2x profit on winning blackjack hands (3x on Saturdays)</li>
<li>$2,500 VIP daily bonus + 25% login loyalty bonus</li>
<li>$10,000 one-time purchase bonus</li><li>75% daily shop discount</li>
<li>One losing-bet refund per day, up to $5,000</li>
<li>Daily mystery reward, Royal power-ups, VIP table (min bet $500)</li></ul>
<form method="post" action="{{ url_for('buy_vip') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">Buy VIP for {{ money(vip_price) }}</button></form></div>
{% else %}
<div class="card"><h2>👑 VIP</h2>
<form method="post" action="{{ url_for('vip_mystery') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">Claim today's VIP mystery reward</button></form></div>
{% endif %}
<div class="card"><h2>Leaderboard</h2>
<table><tr><th>#</th><th>Player</th><th>Balance</th></tr>
<tbody id="live-leaderboard">
{% for name, other in leaderboard %}
<tr><td>{{ loop.index }}</td>
<td>{{ avatar_html(other, 28)|safe }} <a href="{{ url_for('view_profile', username=name) }}">{% if other.vip %}<span class="vip">👑 {{ other.display_name or name }}</span>{% else %}{{ other.display_name or name }}{% endif %}</a></td>
<td>{{ money(other.balance) }}{% if (other.win_streak or 0) >= 2 %}
 🔥{{ other.win_streak }}{% endif %}</td></tr>{% endfor %}</tbody></table></div>
<div class="card"><h2>Change password</h2>
<form method="post" action="{{ url_for('change_password') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Current password</label><input name="current_password" type="password" required>
<label>New password (at least 6 characters)</label><input name="new_password" type="password" required>
<button type="submit">Change password</button></form></div>
</div>
{% endblock %}""",
    "blackjack.html": """{% extends "base.html" %}{% block content %}
""" + CARD_MACRO + """
<div class="card"><h1>{{ '👑 Royal VIP Blackjack' if vip_table else 'Royal Blackjack' }}</h1>
<p>Player: <strong>{{ account.username }}</strong> · Balance: <strong>{{ money(account.balance) }}</strong>
{% if account.force_win %} · <span class="vip">👑 FORCE WIN ON</span>{% endif %}
{% if (account.win_streak or 0) >= 2 %} · 🔥 {{ account.win_streak }} win streak{% endif %}</p>
{% if account.vip and is_saturday %}<p class="vip">👑 Saturday VIP event: 3x blackjack profit!</p>{% endif %}
{% if game %}
 <h2>Dealer</h2><div class="hand">
 {% if game.phase == 'player' %}
  {{ playing_card(game.dealer[0]) }}<div class="playing-card back">🂠</div>
 {% else %}{% for card in game.dealer %}{{ playing_card(card) }}{% endfor %}{% endif %}
 </div>
 <p>{% if game.phase == 'player' %}Dealer shows {{ game.dealer[0][0] }} of {{ game.dealer[0][1] }}
 {% else %}Dealer value: {{ game.dealer_total }}{% endif %}</p>
 <h2>Your hand — {{ hand_value(game.player) }}</h2>
 <div class="hand">{% for card in game.player %}{{ playing_card(card) }}{% endfor %}</div>
 <p>Bet: <strong>{{ money(game.bet) }}</strong></p>
 {% for note in game.notes %}<p>{{ note }}</p>{% endfor %}
 {% if game.phase == 'player' %}
 <div class="row">
  {% for action, label in [('hit','Hit'),('stand','Stand'),('double','Double')] %}
  <form method="post" action="{{ url_for('blackjack_action') }}">
   <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
   <input type="hidden" name="action" value="{{ action }}">
   <button type="submit">{{ label }}</button></form>
  {% endfor %}
 </div>
 {% else %}
 <p class="big">{{ game.result }}</p>
 <p>New balance: <strong>{{ money(account.balance) }}</strong></p>
 <form method="post" action="{{ url_for('blackjack_clear') }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
  <button type="submit">Play another hand</button></form>
 {% endif %}
{% else %}
 <form method="post" action="{{ url_for('blackjack_start') }}">
 <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
 <label>Bet ($){% if vip_table %} — VIP table minimum $500{% endif %}</label>
 <input name="bet" type="number" step="0.01" min="{{ '500' if vip_table else '0.01' }}" required>
 {% if account.vip %}
 <label><input class="check" type="checkbox" name="vip_table" value="1"
   {{ 'checked' if vip_table else '' }}> Royal VIP table (minimum bet $500)</label><br>
 {% endif %}
 <h3>Use power-ups this hand (optional)</h3>
 {% for item_id, item in powerups.items() %}
  {% if account.inventory.get(item_id, 0) > 0 and (account.vip or not item.vip_only) %}
  <label><input class="check" type="checkbox" name="powerups" value="{{ item_id }}">
   {{ item.name }} (owned: {{ account.inventory[item_id] }}) — {{ item.description }}</label><br>
  {% endif %}
 {% endfor %}
 <p class="muted">Unlike the terminal version, power-ups are only used when you tick them.
 Lucky Save / Royal Rescue are only consumed if they actually save a bust.</p>
 <button type="submit">Deal</button></form>
{% endif %}
</div>
{% endblock %}""",
    "shop.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Daily Power-Up Shop</h1>
<p>Balance: <strong>{{ money(account.balance) }}</strong>
{% if account.vip %} · <span class="vip">👑 VIP discount: 75% OFF</span>{% endif %}</p>
{% for item_id in daily_items %}{% set item = powerups[item_id] %}
<div class="card" style="box-shadow:none;border:1px solid #4a3a10">
 <h3>{{ item.name }}{% if item.vip_only %} — VIP EXCLUSIVE{% endif %}</h3>
 <p>{{ item.description }}</p><p>Price: <strong>{{ money(price(account, item_id)) }}</strong>
 · Owned: {{ account.inventory.get(item_id, 0) }}</p>
 {% if item_id in purchased_today %}<p>Already purchased today.</p>
 {% else %}
 <form method="post" action="{{ url_for('shop_buy', item_id=item_id) }}">
 <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
 <button type="submit">Buy {{ item.name }}</button></form>{% endif %}
</div>{% endfor %}</div>
{% endblock %}""",
    "messages.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>Messages</h1>
{% for msg in messages %}
<p><strong>{{ msg.sender }}</strong> → {{ msg.recipient }}
<span class="muted">({{ msg.date }})</span><br>{{ msg.message }}</p><hr>
{% else %}<p>No messages yet.</p>{% endfor %}</div>
<div class="card"><h2>{{ 'Reply to a player' if account.admin else 'Message Admin' }}</h2>
<form method="post"><input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
{% if account.admin %}<label>Recipient username</label><input name="recipient" required>{% endif %}
<label>Message</label><textarea name="message" required rows="4"></textarea>
<button type="submit">Send</button></form></div>
{% endblock %}""",
    "admin.html": """{% extends "base.html" %}{% block content %}
<style>
 .admin-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:16px 0}
 .admin-stat{background:#06231a;color:#f5f0dc;border-radius:12px;padding:16px;text-align:center}
 .admin-stat .num{font-size:26px;font-weight:800;color:#ffd76a}
 .admin-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:16px}
 .player-card{background:#fff;color:#17211c;border-radius:14px;padding:18px;box-shadow:0 8px 30px rgba(0,0,0,.35)}
 .player-card h2{margin:0 0 4px}
 .badge{display:inline-block;background:#e8f0ea;border-radius:999px;padding:2px 10px;margin:2px 2px 2px 0;font-size:13px;font-weight:700}
 .badge.gold{background:#fff3cd}.badge.red{background:#f8d7da}
 .meta{display:grid;grid-template-columns:1fr 1fr;gap:6px 14px;margin:12px 0;font-size:14px}
 .meta b{display:block;font-size:16px}
 .action-group{border-top:1px solid #332a14;padding:12px 0 4px;margin-top:10px}
 .action-group h4{margin:0 0 8px;color:#d9a521;text-transform:uppercase;letter-spacing:1px;font-size:12px}
 .action-group .row button{flex:1}
 .action-group input,.action-group select{margin-bottom:8px}
</style>
<div class="card" style="text-align:center">
<h1 style="margin-bottom:4px">🛠️ Admin Panel</h1>
<p class="muted">Manage players, money, VIP, Force Win and passwords.</p>
<div class="admin-stats">
 <div class="admin-stat"><div class="num">{{ stats.accounts }}</div>Accounts</div>
 <div class="admin-stat"><div class="num">{{ money(stats.total_balance) }}</div>Total player money</div>
 <div class="admin-stat"><div class="num">{{ stats.vip_count }}</div>VIP members</div>
 <div class="admin-stat"><div class="num">{{ stats.community_wins }}/{{ stats.milestone_goal }}</div>Community wins{% if stats.milestone_claimed %} 🏆{% endif %}</div>
 <div class="admin-stat"><div class="num">{{ stats.open_tables }}</div>Open tables</div>
 <div class="admin-stat"><div class="num">{{ stats.pirate_tokens }}</div>Pirate Tokens held</div>
</div>
<form method="get" action="{{ url_for('admin') }}" data-no-ajax="1">
<input name="q" id="player-search" placeholder="🔍 Search players… (Enter)"
 value="{{ request.args.get('q','') }}" style="max-width:420px;margin:0 auto">
</form>
<p class="muted">Showing {{ players|length }} of {{ stats.accounts }} accounts — search to find anyone.</p>
</div>

<div class="card"><h2 style="text-align:center">🌍 Global tools</h2>
<form method="post">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="username" value="ADMIN">
<div class="action-group"><h4>🎉 Event money — give every player</h4>
<input name="amount" type="number" step="0.01" min="0" placeholder="Amount $ for everyone">
<div class="row"><button name="action" value="give_everyone_money" type="submit">Give everyone money</button>
<button name="action" value="give_everyone_lootbox" class="secondary" type="submit">Give everyone a free lootbox</button>
<button name="action" value="community_pool_add" type="submit">💰 Add amount to community pool</button></div>
<p class="muted">Community pool: <strong>{{ money(stats.community_pool) }}</strong>
— players can each take up to $50,000.</p></div>
<div class="action-group"><h4>🖥️ Server settings</h4>
<p>Server is currently
<strong>{{ '🟢 ONLINE' if stats.server_online else '🔴 OFFLINE — players only see the down screen' }}</strong></p>
<input name="server_message" type="text" value="{{ stats.server_message }}"
 placeholder="Message players see while the server is down">
<div class="row">
<button name="action" value="server_message" class="secondary" type="submit">Save down message</button>
<button name="action" value="server_toggle" class="{{ 'danger confirm-first' if stats.server_online else '' }}" type="submit">
{{ '🔴 Turn server OFF' if stats.server_online else '🟢 Turn server ON' }}</button>
</div>
<div style="margin-top:14px">
<button type="submit" formaction="{{ url_for('admin_server_test') }}">🧪 Run server test</button>
<span class="muted">Checks accounts, bots, tables, refunds, jackpot,
tickets, pages and more — and tells you if anything is off.
Best run while the server is OFF.</span>
</div>
{% if server_test %}
<div style="margin-top:14px;background:#1a1608;border-radius:12px;padding:14px 16px">
<strong>🧪 Last test: {{ server_test.at }} by {{ server_test.by }}</strong>
{% set problems = server_test.results|selectattr('ok','equalto',false)|list %}
{% if problems %}
<p style="color:#a4262c"><strong>⚠️ {{ problems|length }} problem(s) found:</strong></p>
{% else %}
<p style="color:#0f6b4f"><strong>✅ All {{ server_test.results|length }} checks passed.</strong></p>
{% endif %}
{% for r in server_test.results %}
<p style="margin:5px 0">{{ '✅' if r.ok else '❌' }}
<strong>{{ r.name }}:</strong> {{ r.detail }}</p>
{% endfor %}
</div>
{% endif %}
</div>
<div class="action-group"><h4>🏆 Community milestone</h4>
<div class="row">
<button name="action" value="milestone_add_win" class="secondary" type="submit">+1 community win</button>
<button name="action" value="milestone_reset" class="danger confirm-first" type="submit">Reset milestone</button>
<button name="action" value="close_all_tables" class="danger confirm-first" type="submit">Close all tables (refund bets)</button>
<button name="action" value="set_jackpot" class="secondary" type="submit">Set jackpot to amount</button>
</div></div>
<div class="action-group" style="border:2px solid #a4262c;border-radius:14px;padding:14px"><h4>😈 ADMIN ABUSE — make it fun, get people on</h4>
<div class="row">
<button name="action" value="admin_abuse" type="submit">💰 $1M to everyone (once)</button>
<button name="action" value="abuse_surge" type="submit">👥 Player surge: 1,000+ online (30 min)</button>
<button name="action" value="abuse_10x" type="submit">📈 10x payouts (15 min)</button>
<button name="action" value="abuse_golden" type="submit">🌟 Golden Hour now</button>
<button name="action" value="abuse_lootbox" type="submit">🎁 Free lootbox for everyone</button>
<button name="action" value="abuse_jackpot" type="submit">🎡 Jackpot +$100M</button>
<button name="action" value="abuse_token" type="submit">🏴‍☠️ Pirate Token for everyone</button>
<button name="action" value="abuse_free" type="submit">🆓 EVERYTHING FREE + 50,000x profits (2 min)</button>
<button name="action" value="abuse_mega" class="danger" type="submit">☠️ MEGA ADMIN ABUSE (everything)</button>
</div></div>
</form></div>

{% if wipe_minutes_left %}
<div class="card" style="border:2px solid #ffd76a;text-align:center">
<h2>↩️ Hard wipe can still be undone</h2>
<p><strong>{{ wipe_minutes_left }} minute(s)</strong> left. After that
the wiped data is gone for good.</p>
<form method="post">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button name="action" value="undo_wipe" class="confirm-first"
 type="submit">↩️ UNDO HARD WIPE — restore everything</button>
</form></div>
{% endif %}
<div class="card"><h2>📈 Player activity</h2>
<p class="muted">Online players over time — dips and spikes.
Now: <strong>{{ activity_now }} online</strong></p>
<canvas id="activity-chart" width="900" height="260"
 style="width:100%;background:#0d0d0d;border:1px solid #4a3a10;
 border-radius:12px"></canvas>
<script>
(function(){
  const data = {{ activity_history|tojson }};
  const canvas = document.getElementById('activity-chart');
  const ctx = canvas.getContext('2d');
  if (!data.length) {
    ctx.fillStyle = '#b8a888'; ctx.font = '20px sans-serif';
    ctx.fillText('Collecting activity… check back in a minute', 30, 130);
    return;
  }
  const max = Math.max(...data.map(d => d[1]), 10) * 1.15;
  const min = Math.min(...data.map(d => d[1]), max);
  ctx.strokeStyle = '#332a14';
  for (let i = 1; i < 5; i++) {
    const y = canvas.height * i / 5;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(canvas.width, y);
    ctx.stroke();
  }
  ctx.beginPath();
  data.forEach((d, i) => {
    const x = data.length === 1 ? canvas.width / 2
      : i / (data.length - 1) * (canvas.width - 20) + 10;
    const y = canvas.height - 15
      - (d[1] - min * 0.8) / (max - min * 0.8) * (canvas.height - 40);
    i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
  });
  ctx.strokeStyle = '#ffd76a'; ctx.lineWidth = 3; ctx.stroke();
  ctx.lineTo(canvas.width - 10, canvas.height);
  ctx.lineTo(10, canvas.height); ctx.closePath();
  ctx.fillStyle = 'rgba(217,165,33,0.18)'; ctx.fill();
  ctx.fillStyle = '#ffd76a'; ctx.font = 'bold 18px sans-serif';
  ctx.fillText('peak ' + Math.max(...data.map(d => d[1])), 14, 26);
})();
</script></div>
<div class="card" style="border:2px solid #a4262c">
<h2>☠️ HARD WIPE — erase ALL player data</h2>
<p>Deletes <strong>every account</strong> and wipes all money, wins,
streaks, friends, messages, tickets, tables, the community pool and
the jackpot. One admin account is kept (same login, balance reset).
Background players stay off until you turn them back on.
<strong>This cannot be undone.</strong></p>
<form method="post">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Admin account to keep</label>
<select name="keep_admin">
{% for p in players %}{% if p.account.admin %}
<option value="{{ p.name }}" {{ 'selected' if p.name == account.username }}>
{{ p.name }}</option>
{% endif %}{% endfor %}
</select>
<label>Type WIPE to confirm</label>
<input name="confirm_wipe" placeholder="WIPE" autocomplete="off">
<button name="action" value="hard_wipe" class="danger confirm-first"
 type="submit">☠️ HARD WIPE EVERYTHING</button>
<button name="action" value="enable_bots" class="secondary"
 type="submit">Turn background players back on</button>
</form></div>

{% if stats.open_tickets %}
<div class="card" style="text-align:center"><h2>🎟️ {{ stats.open_tickets }} open ticket(s)</h2>
<p><a class="btn" href="{{ url_for('tickets') }}">Read tickets</a></p></div>
{% endif %}
<div class="admin-grid" id="player-grid">
{% for player in players %}
{% set name = player.name %}{% set other = player.account %}
<div class="player-card" data-name="{{ name|lower }}">
 <h2>{% if other.vip %}<span class="vip">👑 {{ name }}</span>{% else %}{{ name }}{% endif %}</h2>
 <div>
  {% if other.admin %}<span class="badge gold">Admin</span>{% endif %}
  {% if other.vip %}<span class="badge gold">VIP</span>{% endif %}
  {% if other.force_win %}<span class="badge gold">👑 Force Win ON</span>{% endif %}
  {% if other.banned %}<span class="badge red">Banned</span>{% endif %}
  {% if other.must_reset_password %}<span class="badge red">Password locked</span>{% endif %}
  <span class="badge">{{ '🟢 online now' if player.online else player.last_online }}</span>
 </div>
 <p class="big" style="margin:10px 0 0">{{ money(other.balance) }}</p>
 <div class="meta">
  <span>Friend code<b style="letter-spacing:2px">{{ other.friend_code }}</b></span>
  <span>🔥 Win streak<b>{{ other.win_streak or 0 }} (best {{ other.best_win_streak or 0 }})</b></span>
  <span>💠 V-Bucks Cards<b>{{ other.vbuck_cards|length }} ({{ other.vbuck_cards|selectattr('opened','equalto',false)|list|length }} unopened)</b></span>
  <span>🏴‍☠️ Pirate Tokens<b>{{ other.pirate_tokens or 0 }}</b></span>
  <span>🎁 Free lootboxes<b>{{ other.free_lootboxes or 0 }}</b></span>
  <span>👥 Friends<b>{{ other.friends|length }}</b></span>
  <span>🏦 Loan debt<b>{{ money(other.loan_debt or 0) }}</b></span>
 </div>
 <form method="post">
 <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
 <input type="hidden" name="username" value="{{ name }}">

 <div class="action-group"><h4>💰 Money</h4>
 <input name="amount" type="number" step="0.01" min="0" placeholder="Amount $">
 <div class="row">
 <button name="action" value="add_money" type="submit">Add</button>
 <button name="action" value="remove_money" class="secondary" type="submit">Remove</button>
 <button name="action" value="reset_balance" class="secondary" type="submit">Reset $1,000</button>
 </div></div>

 <div class="action-group"><h4>⚡ Power-up</h4>
 <select name="item_id">
 {% for item_id, item in powerups.items() %}<option value="{{ item_id }}">{{ item.name }}</option>{% endfor %}
 </select>
 <div class="row"><button name="action" value="give_powerup" type="submit">Give power-up (amount = count)</button></div></div>

 <div class="action-group"><h4>👑 VIP &amp; Force Win</h4>
 <div class="row">
 <button name="action" value="grant_vip" type="submit">Grant VIP</button>
 <button name="action" value="revoke_vip" class="secondary" type="submit">Revoke VIP</button>
 <button name="action" value="toggle_force_win" type="submit">Force Win: {{ 'ON' if other.force_win else 'OFF' }}</button>
 {% if other.godly %}
 <button name="action" value="revoke_godly" class="danger confirm-first" type="submit">Revoke GODLY</button>
 <button name="action" value="grant_admin_ticket" class="secondary" type="submit">🎟️ Secret ADMIN ticket</button>
 {% else %}
 <button name="action" value="grant_godly" type="submit">✨ Grant GODLY</button>
 <button name="action" value="grant_admin_ticket" class="secondary" type="submit">🎟️ Secret ADMIN ticket</button>
 {% endif %}
 </div>
 {% if account.username == 'ADMIN' and name != 'ADMIN' %}
 <div class="row" style="margin-top:8px">
 {% if other.admin %}
 <button name="action" value="revoke_admin" class="danger confirm-first" type="submit">Revoke Admin</button>
 {% else %}
 <button name="action" value="grant_admin" type="submit">🛠️ Grant Admin</button>
 {% endif %}
 </div>
 {% endif %}
 </div>

 <div class="action-group"><h4>🎁 Rewards</h4>
 <div class="row">
 <button name="action" value="give_pirate_token" type="submit">🏴‍☠️ Give Pirate Token</button>
 <button name="action" value="give_free_lootbox" type="submit">🎁 Give free lootbox</button>
 </div>
 <div class="row" style="margin-top:8px">
 <button name="action" value="give_vbucks" class="secondary" type="submit">Give V-Bucks Card (amount)</button>
 <button name="action" value="reset_streak" class="secondary" type="submit">Reset win streak</button>
 <button name="action" value="clear_loan" class="secondary" type="submit">Clear loan debt</button>
 </div></div>

 <div class="action-group"><h4>✉️ Message player</h4>
 <input name="admin_message" type="text" placeholder="Message to {{ name }}">
 <div class="row"><button name="action" value="message_player" type="submit">Send message</button></div></div>

 <div class="action-group"><h4>🔑 Password</h4>
 <input name="new_password" type="text" placeholder="New password">
 <div class="row"><button name="action" value="reset_password" type="submit">Reset password</button></div></div>

 {% if name != 'ADMIN' %}
 <div class="action-group"><h4>⚠️ Danger zone</h4>
 <div class="row">
 {% if other.banned %}
 <button name="action" value="unban" class="secondary" type="submit">Unban</button>
 {% else %}
 <button name="action" value="ban" class="danger" type="submit">Ban</button>
 {% endif %}
 <button name="action" value="delete" class="danger confirm-first" type="submit">Delete account</button>
 </div></div>
 {% endif %}
 </form>
</div>
{% endfor %}
</div>
<script>
document.getElementById('player-search').addEventListener('input', e => {
  const q = e.target.value.trim().toLowerCase();
  document.querySelectorAll('.player-card').forEach(card => {
    card.style.display = card.dataset.name.includes(q) ? '' : 'none';
  });
});
document.querySelectorAll('.confirm-first').forEach(btn => {
  btn.addEventListener('click', e => {
    if (!btn.dataset.armed) {
      e.preventDefault();
      btn.dataset.armed = '1';
      btn.dataset.label = btn.textContent;
      btn.textContent = '⚠️ Tap again to confirm';
      setTimeout(() => { delete btn.dataset.armed; btn.textContent = btn.dataset.label; }, 4000);
    }
  });
});
</script>
{% endblock %}""",
    "friends.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>👥 Friends</h1>
<h2>💸 Send money</h2>
<form method="post" action="{{ url_for('send_money') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Username</label><input name="to" required>
<label>Amount</label>
<input name="amount" type="number" min="1" required>
<button type="submit">💸 Send money</button></form>
<p>Your friend code is</p>
<p class="big" style="letter-spacing:6px">{{ account.friend_code }}</p>
<p class="muted">Give this 4-digit code to a friend so they can add you.
You add them with their code:</p>
<form method="post" action="{{ url_for('friends_add') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Friend's 4-digit code</label>
<input name="code" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" required
 placeholder="e.g. 1234">
<button type="submit">Send friend request</button></form></div>

{% if requests %}
<div class="card"><h2>Friend requests</h2>
{% for name in requests %}
<div class="row"><strong>{{ name }}</strong> wants to be your friend
<form method="post" action="{{ url_for('friends_respond') }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="username" value="{{ name }}">
<button name="decision" value="accept" type="submit">Accept</button>
<button name="decision" value="decline" class="secondary" type="submit">Decline</button>
</form></div>
{% endfor %}</div>
{% endif %}

{% if invites %}
<div class="card"><h2>🃏 Table invites</h2>
{% for table in invites %}
<div class="row"><span><strong>{{ table.host }}</strong> invited you to a
{{ {'dealer':'vs Dealer','pot':'winner-takes-the-pot','final':'👑 FINAL SHOWDOWN','blackjack':'Blackjack'}[table.mode] }}
3 Card Poker table ({{ table.players|length }} seated)</span>
<form method="post" action="{{ url_for('poker_table_action', table_id=table.id) }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="action" value="join">
<input type="hidden" name="redirect" value="1">
<button type="submit">Join table</button></form></div>
{% endfor %}</div>
{% endif %}

<div class="card"><h2>👥 Players</h2>
<p class="muted">Bots are always around. Add one as a friend, invite them
to a table, and they'll play (and chat) with you.</p>
<div style="max-height:380px;overflow:auto">
{% for bot in bots %}
<div class="row" style="justify-content:space-between;border-bottom:1px solid #eee;padding:8px 0">
<span>{{ '🟢' if bot.online else '⚪' }} {% if bot.vip %}👑 {% endif %}<strong>{{ bot.username }}</strong>
<span class="muted">code {{ bot.friend_code }}</span></span>
{% if bot.already_friend %}<span class="muted">Friends ✓</span>
{% else %}
<form method="post" action="{{ url_for('friends_add') }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="code" value="{{ bot.friend_code }}">
<button type="submit">Add bot</button></form>
{% endif %}
</div>
{% endfor %}</div></div>
<div class="card"><h2>Your friends ({{ friends|length }})</h2>
{% for friend in friends %}
<div class="row"><span>{{ '🟢' if friend.online else '⚪' }}
{% if friend.vip %}<span class="vip">👑 {{ friend.username }}</span>{% else %}<strong>{{ friend.username }}</strong>{% endif %}
<span class="muted">{{ friend.last_online }}</span>
{% if friend.win_streak >= 2 %} 🔥{{ friend.win_streak }} win streak{% endif %}</span>
{% if account.vip and friend.vip %}
<form method="post" action="{{ url_for('poker_create') }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="mode" value="final">
<input type="hidden" name="invite" value="{{ friend.username }}">
<button type="submit">👑 Final Showdown</button></form>
{% endif %}
<form method="post" action="{{ url_for('friends_remove') }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="username" value="{{ friend.username }}">
<button class="secondary" type="submit">Remove</button></form></div>
{% else %}<p>No friends yet — swap 4-digit codes and add each other!</p>{% endfor %}
<p><a class="btn" href="{{ url_for('poker') }}">🃏 Play 3 Card Poker with friends</a></p>
</div>
<script>
let known = {{ counts|tojson }};
setInterval(async () => {
  try {
    const r = await fetch("{{ url_for('friends_state') }}");
    if (!r.ok) return;
    const now = await r.json();
    if (now.requests !== known.requests || now.invites !== known.invites) location.reload();
    known = now;
  } catch (e) {}
}, 5000);
</script>
{% endblock %}""",
    "poker.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>🃏 Card Tables</h1>
<p>Balance: <strong>{{ money(account.balance) }}</strong> ·
Your friend code: <strong style="letter-spacing:3px">{{ account.friend_code }}</strong></p>
<h2>Create a table</h2>
<form method="post" action="{{ url_for('poker_create') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label><input class="check" type="radio" name="mode" value="blackjack">
<strong>Blackjack with friends</strong> — everyone plays their own hand
against the dealer at the same table. Hit / Stand / Double, chat while
you play.</label><br>
<label><input class="check" type="radio" name="mode" value="dealer" checked>
<strong>Vs Dealer</strong> — everyone at the table plays against the dealer
(dealer needs Queen-high to qualify). Works solo too.</label><br>
<label><input class="check" type="radio" name="mode" value="pot">
<strong>Winner takes the pot</strong> — friends play against each other,
best hand wins everyone's bets. Needs at least 2 players.</label><br>
<label><input class="check" type="radio" name="mode" value="final">
<strong>👑 Final Showdown</strong> — VIP vs VIP friend, 1v1. Both players
confirm, then <strong>ALL</strong> of both players' money goes in the pot.
Winner takes all. No folding.</label>
<h3>Invite friends</h3>
{% for friend in friends %}
<label><input class="check" type="checkbox" name="invite" value="{{ friend.username }}">
{{ '🟢' if friend.online else '⚪' }} {{ friend.username }}</label><br>
{% else %}<p class="muted">No friends yet — <a href="{{ url_for('friends') }}">add some with their 4-digit code</a>,
or create a vs Dealer table and play solo.</p>{% endfor %}
<br><button type="submit">Create table</button></form></div>

{% if invites %}
<div class="card"><h2>Invites for you</h2>
{% for table in invites %}
<div class="row"><span><strong>{{ table.host }}</strong>'s
{{ {'dealer':'vs Dealer','pot':'winner-takes-the-pot','final':'👑 FINAL SHOWDOWN','blackjack':'Blackjack'}[table.mode] }} table
({{ table.players|length }} seated: {{ table.players|join(', ') }})</span>
<form method="post" action="{{ url_for('poker_table_action', table_id=table.id) }}" style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="action" value="join">
<input type="hidden" name="redirect" value="1">
<button type="submit">Join</button></form></div>
{% endfor %}</div>
{% endif %}

{% if my_tables %}
<div class="card"><h2>Your tables</h2>
{% for table in my_tables %}
<p><a class="btn" href="{{ url_for('poker_table', table_id=table.id) }}">Open table</a>
{{ {'dealer':'Vs Dealer','pot':'Winner takes the pot','final':'👑 FINAL SHOWDOWN','blackjack':'Blackjack'}[table.mode] }} ·
host {{ table.host }} · {{ table.players|length }} seated · {{ table.phase }}</p>
{% endfor %}</div>
{% endif %}

<div class="card"><h2>How to play</h2>
<p>Place an <strong>ante</strong> (min $1), get 3 cards, then <strong>Play</strong>
(match your ante) or <strong>Fold</strong> (lose the ante). Keep enough balance
to match your ante if you want to play.</p>
<p>Hand rankings: straight flush &gt; three of a kind &gt; straight &gt; flush
&gt; pair &gt; high card. A-2-3 is the lowest straight.</p>
<p><strong>Pair Plus</strong> side bet pays on your hand alone, win or fold:
pair 5:1 · flush 10:1 · straight 20:1 · three of a kind 50:1 · straight flush 100:1.</p>
<p><strong>Vs Dealer:</strong> dealer needs Queen-high or better to qualify.
If they don't, your ante pays 1:1 and your play bet pushes. Straight or better
also wins an ante bonus (straight 5:1, trips 15:1, straight flush 25:1). Wins pay 2x your bet in profit!</p>
<p><strong>Winner takes the pot:</strong> antes and play bets go in the pot,
best hand among players who played wins it all. Ties split.</p></div>
<script>
let knownInvites = {{ invites|length }};
setInterval(async () => {
  try {
    const r = await fetch("{{ url_for('friends_state') }}");
    if (!r.ok) return;
    const now = await r.json();
    if (now.invites !== knownInvites) location.reload();
  } catch (e) {}
}, 5000);
</script>
{% endblock %}""",
    "table.html": """{% extends "base.html" %}{% block content %}
<div class="card" id="table-app"><p>Loading table…</p></div>
<script>
const TABLE_ID = {{ table_id|tojson }};
const CSRF = {{ csrf_token()|tojson }};
const SUITS = {Hearts:'♥', Diamonds:'♦', Clubs:'♣', Spades:'♠'};
let lastJson = '';
let armedAction = null;
let armedUntil = 0;
let pendingData = null;

function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function fmt(n){return '$'+Number(n).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});}
function cardHtml(card){
  if(!card) return '<div class="playing-card back">🂠</div>';
  const red = (card[1]==='Hearts'||card[1]==='Diamonds') ? ' red' : '';
  return `<div class="playing-card${red}"><div>${esc(card[0])}</div><div>${SUITS[card[1]]}</div></div>`;
}
function backs(n){let h='';for(let i=0;i<n;i++)h+=cardHtml(null);return h;}

function arm(btn, action){
  if (armedAction === action && Date.now() < armedUntil) {
    armedAction = null;
    act(action);
    return;
  }
  armedAction = action;
  armedUntil = Date.now() + 8000;
  btn.textContent = '⚠️ Tap again to confirm';
  setTimeout(() => {
    if (armedAction === action) {
      armedAction = null;
      if (pendingData) { const d = pendingData; pendingData = null; render(d); }
      else { lastJson=''; poll(); }
    }
  }, 8100);
}
function armLabel(action, label){
  return (armedAction === action && Date.now() < armedUntil)
    ? '⚠️ Tap again to confirm' : label;
}
async function act(action, extra){
  const body = new FormData();
  body.append('csrf_token', CSRF);
  body.append('action', action);
  for (const k in (extra||{})) body.append(k, extra[k]);
  try {
    const r = await fetch(`/poker/table/${TABLE_ID}/action`, {method:'POST', body});
    const data = await r.json();
    if (!r.ok) { alert(data.error || 'Something went wrong'); return; }
    if (data.closed) { lastJson = ''; poll(); return; }
    lastJson = '';
    render(data);
  } catch(e) { alert('Connection problem — try again'); }
}

function render(t){
  const active = document.activeElement;
  const activeId = active && active.id ? active.id : null;
  const keep = {};
  for (const id of ['ante','pair-plus','invite-select','chat-input']) {
    const el = document.getElementById(id);
    if (el) keep[id] = el.value;
  }
  const me = t.players.find(p => p.username === t.me);
  const myBet = me ? me.bet : null;
  let h = `<h1>${t.mode==='blackjack' ? '♠ Blackjack with Friends' : '🃏 3 Card Poker — ' + (t.mode==='dealer' ? 'Vs Dealer' : t.mode==='final' ? '👑 FINAL SHOWDOWN' : 'Winner Takes the Pot')}</h1>`;
  h += `<p>Host: <strong>${esc(t.host)}</strong> · Round ${t.round} · Phase: <strong>${esc(t.phase)}</strong>`;
  if (t.pot > 0) h += ` · Pot/bets: <strong>${fmt(t.pot)}</strong>`;
  h += `<br>Your balance: <strong>${fmt(t.my_balance)}</strong></p>`;

  if (t.mode === 'dealer' || t.mode === 'blackjack') {
    h += '<h2>Dealer</h2><div class="hand">';
    if (t.dealer_hand) { for (const c of t.dealer_hand) h += cardHtml(c); }
    else if (t.phase === 'deciding' || t.phase === 'playing') h += backs(3);
    else h += '<span class="muted">Waiting for the deal…</span>';
    h += '</div>';
    if (t.dealer_hand_name) h += `<p>Dealer: <strong>${esc(t.dealer_hand_name)}</strong></p>`;
  }

  for (const p of t.players) {
    const isMe = p.username === t.me;
    h += `<div class="card" style="box-shadow:none;border:1px solid #4a3a10">`;
    h += `<h3>${p.online ? '🟢' : '⚪'} ${p.vip ? '👑 ' : ''}${esc(p.username)}${isMe ? ' (you)' : ''}${p.is_host ? ' · host' : ''}${p.seated ? '' : ' · left'}${p.win_streak >= 2 ? ' 🔥' + p.win_streak : ''}${p.force_win ? ' 👑 FORCE WIN ON' : ''}</h3>`;
    if (t.mode === 'final') h += `<p>Balance: <strong>${fmt(p.balance)}</strong>${t.phase==='confirm' ? (p.confirmed ? ' · 👑 CONFIRMED ALL IN' : ' · waiting to confirm…') : ''}</p>`;
    if (p.bet) {
      h += '<div class="hand">';
      if (p.bet.hand) { for (const c of p.bet.hand) h += cardHtml(c); }
      else h += backs(3);
      h += '</div>';
      if (p.bet.hand_name) h += `<p><strong>${esc(p.bet.hand_name)}</strong></p>`;
      else if (p.bet.hand_total !== null && p.bet.hand_total !== undefined) h += `<p>Total: <strong>${p.bet.hand_total}</strong></p>`;
      h += `<p>Ante ${fmt(p.bet.ante)}`;
      if (p.bet.pair_plus > 0) h += ` · Pair Plus ${fmt(p.bet.pair_plus)}`;
      if (p.bet.play > 0) h += ` · ${t.mode==='blackjack' ? 'Doubled' : 'Play'} ${fmt(p.bet.play)}`;
      if (p.bet.folded) h += ' · <strong>Folded</strong>';
      else if (t.phase === 'deciding') h += p.bet.decided ? ' · <strong>Playing</strong>' : ' · deciding…';
      else if (t.phase === 'playing') h += p.bet.decided ? ' · <strong>Done</strong>' : ' · playing…';
      h += '</p>';
      if (p.bet.result) h += `<p><strong>${esc(p.bet.result)}</strong></p>`;
      if (p.bet.pair_plus_result) h += `<p>${esc(p.bet.pair_plus_result)}</p>`;
    } else if (t.phase === 'betting') {
      h += '<p class="muted">Placing bet…</p>';
    } else {
      h += '<p class="muted">Sitting out this round</p>';
    }
    if (t.am_host && !p.is_host && p.seated && (t.phase==='lobby'||t.phase==='showdown')) {
      h += `<button class="secondary" onclick="act('remove_player',{username:'${esc(p.username)}'})">Remove</button>`;
    }
    h += '</div>';
  }

  if (t.invited.length) h += `<p class="muted">Invited: ${t.invited.map(esc).join(', ')}</p>`;

  // --- controls ---
  h += '<div class="row">';
  if (!t.am_seated && t.am_invited) {
    h += `<button onclick="act('join')">Join this table</button>`;
  }
  if (t.am_host && (t.phase==='lobby'||t.phase==='showdown')) {
    const label = t.phase==='lobby' ? 'Start round' : 'Next round';
    h += `<button onclick="act('start_round')">${label}</button>`;
  }
  if (t.am_host && t.phase==='betting') {
    h += `<button class="secondary" onclick="act('deal_now')">Deal now (skip players who haven't bet)</button>`;
  }
  if (t.am_host && t.phase==='playing') {
    h += `<button class="secondary" onclick="act('showdown_now')">Finish round now (undecided players stand)</button>`;
  }
  if (t.am_host && t.phase==='deciding') {
    h += `<button class="secondary" onclick="act('showdown_now')">Showdown now (undecided players fold)</button>`;
  }
  if (t.am_seated) {
    h += `<button class="secondary" onclick="arm(this,'leave')">${armLabel('leave','Leave table')}</button>`;
  }
  if (t.am_host) {
    h += `<button class="danger" onclick="arm(this,'close')">${armLabel('close','Close table')}</button>`;
  }
  h += '</div>';

  if (t.am_seated && t.phase==='betting' && !myBet) {
    h += `<form id="bet-form"><label>${t.mode==='blackjack' ? 'Bet ($)' : 'Ante ($) — keep enough to match it if you play'}</label>
      <input id="ante" type="number" step="0.01" min="1" value="10" required>`;
    if (t.mode !== 'blackjack') {
      h += `<label>Pair Plus side bet ($) — optional, 0 for none</label>
      <input id="pair-plus" type="number" step="0.01" min="0" value="0">`;
    }
    h += `<button type="submit">Place bet</button></form>`;
  }
  if (t.am_seated && t.phase==='playing' && myBet && !myBet.decided) {
    h += `<div class="row"><button onclick="act('hit')">Hit</button>
      <button onclick="act('stand')">Stand</button>
      <button onclick="act('double')">Double (match ${fmt(myBet.ante)})</button></div>`;
  }
  if (t.am_seated && t.phase==='deciding' && myBet && !myBet.decided) {
    h += `<div class="row"><button onclick="act('play')">Play (match ${fmt(myBet.ante)})</button>
      <button class="danger" onclick="act('fold')">Fold (lose ante)</button></div>`;
  }
  if (t.am_host && t.inviteable_friends.length) {
    h += `<div class="row"><select id="invite-select" style="width:auto">`;
    for (const name of t.inviteable_friends) h += `<option value="${esc(name)}">${esc(name)}</option>`;
    h += `</select><button class="secondary" onclick="act('invite',{username:document.getElementById('invite-select').value})">Invite friend</button></div>`;
  }
  if (t.phase==='confirm' && t.am_seated) {
    const iConfirmed = t.confirmations.includes(t.me);
    h += `<div class="flash"><strong>⚠️ FINAL SHOWDOWN:</strong> confirming throws
      <strong>ALL your money (${fmt(t.my_balance)})</strong> into the pot.
      Best 3-card hand wins everything. There is no folding.</div>`;
    if (!iConfirmed) {
      h += `<div class="row"><button class="danger" onclick="arm(this,'confirm_allin')">${armLabel('confirm_allin','👑 CONFIRM — ALL IN')}</button>
        <button class="secondary" onclick="act('decline_allin')">Decline</button></div>`;
    } else {
      h += '<p class="muted">You confirmed. Waiting for your friend to confirm…</p>';
    }
  }
  if (t.phase==='lobby') h += '<p class="muted">Waiting in the lobby. The host starts the round when everyone is in.</p>';
  if (t.phase==='betting' && myBet) h += '<p class="muted">Bet placed — waiting for the other players…</p>';
  if (t.phase==='deciding' && myBet && myBet.decided) h += '<p class="muted">Waiting for the other players to decide…</p>';
  if (t.phase==='playing' && myBet && myBet.decided) h += '<p class="muted">Waiting for the other players…</p>';
  if (t.mode==='final' && t.phase==='lobby') {
    const vipCount = t.players.filter(p => p.vip).length;
    h += `<p class="muted">👑 Final Showdown needs: exactly 2 players seated
      (now ${t.players.length}), both VIP (now ${vipCount}), and friends.
      ${t.am_host ? 'Tap Start round when your friend is seated — then BOTH of you tap CONFIRM.' : 'The host taps Start round, then BOTH of you tap CONFIRM.'}</p>`;
  }

  h += '<h3>💬 Table chat</h3><div id="chat-box" style="max-height:220px;overflow-y:auto;border:1px solid #4a3a10;border-radius:10px;padding:10px;margin-bottom:8px">';
  if (t.chat && t.chat.length) {
    for (const m of t.chat) h += `<p style="margin:4px 0"><strong>${esc(m.sender)}:</strong> ${esc(m.text)}</p>`;
  } else {
    h += '<p class="muted">No messages yet — say hi!</p>';
  }
  h += '</div>';
  if (t.am_seated) {
    h += `<form id="chat-form" class="row">
      <input id="chat-input" maxlength="300" placeholder="Chat with your friends at the table…" style="flex:1;width:auto;margin:0">
      <button type="submit">Send</button></form>`;
  }
  if (t.log.length) {
    h += '<h3>Table log</h3>' + t.log.slice().reverse().map(m=>`<p class="muted">${esc(m)}</p>`).join('');
  }
  h += '<p><a href="/poker">← Back to poker lobby</a> · <a href="/friends">Friends</a></p>';

  document.getElementById('table-app').innerHTML = h;
  for (const id in keep) {
    const el = document.getElementById(id);
    if (el && keep[id] !== '') el.value = keep[id];
  }
  if (activeId && keep[activeId] !== undefined) {
    const el = document.getElementById(activeId);
    if (el) {
      el.focus();
      try { el.setSelectionRange(el.value.length, el.value.length); }
      catch(e) {}
    }
  }
  const chatBox = document.getElementById('chat-box');
  if (chatBox) chatBox.scrollTop = chatBox.scrollHeight;
  const chatForm = document.getElementById('chat-form');
  if (chatForm) chatForm.addEventListener('submit', e => {
    e.preventDefault();
    const input = document.getElementById('chat-input');
    const text = input.value.trim();
    if (text) { input.value = ''; act('chat', {text}); }
  });
  const form = document.getElementById('bet-form');
  if (form) form.addEventListener('submit', e => {
    e.preventDefault();
    act('bet', {
      ante: document.getElementById('ante').value,
      pair_plus: (document.getElementById('pair-plus') || {}).value || '0'
    });
  });
}

async function poll(){
  try {
    const r = await fetch(`/poker/table/${TABLE_ID}/state`);
    if (r.status === 404) {
      document.getElementById('table-app').innerHTML =
        '<h1>Table closed</h1><p>This table no longer exists.</p><p><a class="btn" href="/poker">Back to poker lobby</a></p>';
      return;
    }
    if (!r.ok) return;
    const data = await r.json();
    const json = JSON.stringify(data);
    if (json === lastJson) return;
    lastJson = json;
    const active = document.activeElement;
    const typing = active && ['chat-input','ante','pair-plus',
      'invite-select'].includes(active.id) && active.value;
    if (typing) { pendingData = data; return; }
    render(data);
  } catch(e) {}
}
document.getElementById('table-app').addEventListener('focusout', () => {
  setTimeout(() => {
    if (pendingData) {
      const d = pendingData; pendingData = null; render(d);
    }
  }, 150);
});
poll();
setInterval(poll, 2000);
</script>
{% endblock %}""",
    "lootbox.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center"><h1>🎁 Lootbox</h1>
<p>Balance: <strong id="balance">{{ money(account.balance) }}</strong> ·
💠 V-Bucks Cards: <strong id="vbucks">{{ account.vbuck_cards|selectattr('opened','equalto',false)|list|length }} unopened</strong> ·
🎁 Free spins: <strong id="free-spins">{{ account.free_lootboxes or 0 }}</strong></p>
<div id="reel" style="font-size:34px;font-weight:800;border:3px solid #b8860b;
border-radius:14px;padding:34px 12px;margin:18px 0;background:#fff8e1">🎁 ? ? ? 🎁</div>
<button id="spin" style="font-size:20px;padding:16px 34px">
{{ 'Spin FREE lootbox' if (account.free_lootboxes or 0) > 0 else 'Spin for ' + money(cost) }}
</button>
<p id="result" class="big"></p>
<h3>Prizes</h3>
{% for prize in prizes %}
<p>{{ prize.label }} <span class="muted">({{ prize.weight }}% chance)</span></p>
{% endfor %}
<p class="muted">One spin costs {{ money(cost) }} unless you have a free
spin (promo codes can give free spins).</p>
<p>🏆 Launch weekend milestone: <strong>{{ milestone_wins }}/{{ milestone_goal }}
community wins</strong>{% if milestone_claimed %} — reached! Everyone got a
free spin 🎉{% else %} — at {{ milestone_goal }}, everyone gets a free spin!{% endif %}</p></div>
{% if account.lootbox_history %}
<div class="card"><h2>Recent spins</h2>
{% for entry in account.lootbox_history|reverse %}
<p>{{ entry }}</p>{% endfor %}</div>
{% endif %}
<script>
const PRIZES = {{ prize_labels|tojson }};
const CSRF = {{ csrf_token()|tojson }};
const reel = document.getElementById('reel');
const result = document.getElementById('result');
const button = document.getElementById('spin');
function fmt(n){return '$'+Number(n).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});}
button.addEventListener('click', async () => {
  button.disabled = true;
  result.textContent = '';
  let ticks = 0;
  const timer = setInterval(() => {
    reel.textContent = '🎁 ' + PRIZES[Math.floor(Math.random()*PRIZES.length)] + ' 🎁';
    ticks++;
  }, 90);
  const body = new FormData();
  body.append('csrf_token', CSRF);
  try {
    const r = await fetch("{{ url_for('lootbox_spin') }}", {method:'POST', body});
    const data = await r.json();
    await new Promise(res => setTimeout(res, 1600));
    clearInterval(timer);
    if (!r.ok) {
      reel.textContent = '🎁 ? ? ? 🎁';
      result.textContent = data.error || 'Something went wrong';
    } else {
      reel.textContent = '🎉 ' + data.prize + ' 🎉';
      result.textContent = 'You won: ' + data.prize + (data.free ? ' (free spin!)' : '');
      document.getElementById('balance').textContent = fmt(data.balance);
      document.getElementById('vbucks').textContent = data.vbuck_cards + ' unopened';
      if (data.prize.includes('V-Bucks Card')) {
        result.innerHTML += ' — <a href="/vbucks">open your card!</a>';
      }
      document.getElementById('free-spins').textContent = data.free_lootboxes;
      button.textContent = data.free_lootboxes > 0 ? 'Spin FREE lootbox' : 'Spin for ' + fmt(data.cost);
    }
  } catch(e) {
    clearInterval(timer);
    result.textContent = 'Connection problem — try again';
  }
  button.disabled = false;
});
</script>
{% endblock %}""",
    "vbucks.html": """{% extends "base.html" %}{% block content %}
<style>
 .vcard{position:relative;border-radius:16px;padding:22px;color:#fff;overflow:hidden;
  background:linear-gradient(135deg,#3b0f8f 0%,#7b2ff7 45%,#00c2ff 100%);
  box-shadow:0 12px 34px rgba(59,15,143,.5);text-align:center}
 .vcard::after{content:"";position:absolute;inset:0;
  background:linear-gradient(115deg,transparent 30%,rgba(255,255,255,.35) 48%,transparent 62%);
  transform:translateX(-120%);animation:shine 3.2s ease-in-out infinite}
 @keyframes shine{0%,55%{transform:translateX(-120%)}85%,100%{transform:translateX(120%)}}
 .vcard .vlogo{font-size:74px;font-weight:900;line-height:1;text-shadow:0 4px 0 rgba(0,0,0,.35);
  font-style:italic}
 .vcard .amount{font-size:34px;font-weight:900;letter-spacing:1px}
 .vcard .kind{letter-spacing:4px;font-weight:700;opacity:.92}
 .vcard.opened{filter:grayscale(.55) brightness(.85)}
 .vcard.opened::after{animation:none}
 .cards-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px}
 #open-overlay{position:fixed;inset:0;background:rgba(3,10,24,.88);display:none;
  align-items:center;justify-content:center;z-index:50;flex-direction:column;gap:18px}
 #open-overlay.show{display:flex}
 #open-card{width:min(340px,86vw);transform-style:preserve-3d}
 #open-card.flip{animation:cardflip 2.4s cubic-bezier(.2,.8,.25,1) forwards}
 @keyframes cardflip{
  0%{transform:scale(.4) rotateY(0deg) rotate(-6deg);filter:brightness(.6)}
  35%{transform:scale(1.08) rotateY(540deg) rotate(3deg);filter:brightness(1.5)}
  60%{transform:scale(1) rotateY(720deg) rotate(0deg);filter:brightness(1.9)}
  100%{transform:scale(1.04) rotateY(720deg);filter:brightness(1.12)}}
 .confetti{position:absolute;top:-12px;width:10px;height:16px;opacity:.95;
  animation:fall linear forwards}
 @keyframes fall{to{transform:translateY(105vh) rotate(720deg);opacity:.15}}
 #open-result{color:#fff;font-size:26px;font-weight:800;text-align:center;min-height:34px}
</style>
<div class="card" style="text-align:center"><h1>💠 V-Bucks Cards</h1>
<p class="muted">Fortnite V-Bucks cards you won from the lootbox.
Tap a card to open it.</p>
<p><strong>{{ unopened|length }}</strong> unopened ·
<strong>{{ opened|length }}</strong> opened
{% if opened %} · {{ "{:,}".format(opened_total) }} V-Bucks opened in total{% endif %}</p></div>

{% if unopened %}
<div class="cards-grid">
{% for card in unopened %}
<div>
 <div class="vcard">
  <div class="vlogo">V</div>
  <div class="amount">{{ "{:,}".format(card.amount) }}</div>
  <div class="kind">V-BUCKS CARD</div>
 </div>
 <button class="open-btn" data-index="{{ card.index }}"
  style="width:100%;margin-top:10px;font-size:17px">✨ Open card</button>
</div>
{% endfor %}
</div>
{% else %}
<div class="card" style="text-align:center"><p>No unopened cards right now.</p>
<p><a class="btn" href="{{ url_for('lootbox') }}">🎁 Spin the lootbox</a></p></div>
{% endif %}

{% if opened %}
<div class="card"><h2>Opened cards</h2>
<div class="cards-grid">
{% for card in opened %}
<div class="vcard opened">
 <div class="vlogo">V</div>
 <div class="amount">{{ "{:,}".format(card.amount) }}</div>
 <div class="kind">V-BUCKS · OPENED</div>
</div>
{% endfor %}
</div></div>
{% endif %}

<div id="open-overlay">
 <div id="open-card" class="vcard">
  <div class="vlogo">V</div>
  <div class="amount" id="open-amount">?</div>
  <div class="kind">V-BUCKS CARD</div>
 </div>
 <div id="open-result"></div>
 <button id="open-close" style="display:none;font-size:17px">Awesome!</button>
</div>
<script>
const CSRF = {{ csrf_token()|tojson }};
const overlay = document.getElementById('open-overlay');
const openCard = document.getElementById('open-card');
const openAmount = document.getElementById('open-amount');
const openResult = document.getElementById('open-result');
const closeBtn = document.getElementById('open-close');
function confetti(){
  const colors = ['#ffd76a','#7b2ff7','#00c2ff','#ff5da2','#7dff8a','#ffffff'];
  for (let i = 0; i < 90; i++) {
    const piece = document.createElement('div');
    piece.className = 'confetti';
    piece.style.left = Math.random() * 100 + 'vw';
    piece.style.background = colors[i % colors.length];
    piece.style.animationDuration = (1.6 + Math.random() * 1.8) + 's';
    piece.style.animationDelay = (Math.random() * 0.7) + 's';
    overlay.appendChild(piece);
    setTimeout(() => piece.remove(), 4200);
  }
}
document.querySelectorAll('.open-btn').forEach(btn => {
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    const body = new FormData();
    body.append('csrf_token', CSRF);
    body.append('index', btn.dataset.index);
    let data = null;
    try {
      const r = await fetch("{{ url_for('vbucks_open') }}", {method:'POST', body});
      data = await r.json();
      if (!r.ok) throw new Error(data.error || 'failed');
    } catch(e) {
      btn.disabled = false;
      alert('Could not open that card — try again.');
      return;
    }
    openAmount.textContent = Number(data.amount).toLocaleString();
    openResult.textContent = '';
    closeBtn.style.display = 'none';
    overlay.classList.add('show');
    openCard.classList.remove('flip');
    void openCard.offsetWidth;
    openCard.classList.add('flip');
    setTimeout(confetti, 900);
    setTimeout(() => {
      openResult.textContent = '🎉 ' + Number(data.amount).toLocaleString() + ' V-Bucks card opened!';
      closeBtn.style.display = '';
    }, 2100);
  });
});
closeBtn.addEventListener('click', () => location.reload());
</script>
{% endblock %}""",
    "tickets.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>🎟️ Support Tickets</h1>
<p class="muted">{{ 'All tickets (you are admin). Players open tickets when banned or locked out.'
 if account.admin else 'Your tickets with the admin.' }}</p></div>

{% if not account.admin %}
<div class="card"><h2>Open a ticket</h2>
<form method="post" action="{{ url_for('ticket_create') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Subject</label><input name="subject" required maxlength="120">
<label>Message</label><textarea name="message" required rows="3"></textarea>
<button type="submit">Open ticket</button></form></div>
{% endif %}

{% for ticket in tickets %}
<div class="card">
<h2>{{ ticket.subject }}
<span class="muted">· {{ ticket.username }} · {{ ticket.status }}</span></h2>
{% for msg in ticket.messages %}
<p><strong>{{ msg.sender }}</strong><br>
{{ msg.text }}</p>
{% endfor %}
{% if ticket.status == 'open' %}
<form method="post" action="{{ url_for('ticket_reply', ticket_id=ticket.id) }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Reply</label><textarea name="message" required rows="2"></textarea>
<div class="row">
<button type="submit">Send reply</button>
{% if account.admin %}
<button name="action" value="close" class="secondary" type="submit">Close ticket</button>
{% if ticket.username in bot_names %}
<button name="action" value="unban_close" type="submit">Unban {{ ticket.username }} + close</button>
{% endif %}
{% endif %}
</div></form>
{% if account.admin %}
<form method="post" action="{{ url_for('ticket_reply', ticket_id=ticket.id) }}"
 style="margin-top:14px;background:#1a1608;border-radius:12px;padding:14px">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<strong>🛠️ Admin options for {{ ticket.username }}</strong>
<label>New password (at least 6 characters)</label>
<input name="new_password" type="text" placeholder="Type their new password">
<div class="row">
<button name="action" value="reset_password_close" type="submit">
🔑 Reset password + close ticket</button>
<button name="action" value="reset_password" class="secondary" type="submit">
Reset password only</button>
</div></form>
{% endif %}
{% endif %}
</div>
{% else %}
<div class="card"><p>No tickets. Peace and quiet.</p></div>
{% endfor %}
{% endblock %}""",

    "slots.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center">
<h1>🎰 Slots</h1>
<p class="muted">Balance: <strong>{{ money(account.balance) }}</strong> ·
🎸🎸🎸 = 5000x your bet · three of a kind pays big · two matching pays 2x</p>
<div id="reels" style="font-size:76px;letter-spacing:14px;margin:18px 0">
🎰🎰🎰</div>
<p id="slot-result" class="big"></p>
<form id="slot-form" method="post" action="{{ url_for('slots_spin') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Bet</label>
<input name="bet" type="number" min="1" value="{{ last_bet or 1000 }}" required>
<button type="submit">🎰 SPIN</button></form>
</div>
<script>
document.getElementById('slot-form').addEventListener('submit', e => {
  const symbols = ['👑','💀','🦇','🖤','🎸','⭐','🍒','💎'];
  const reels = document.getElementById('reels');
  let ticks = 0;
  const spin = setInterval(() => {
    reels.textContent = [0,1,2].map(() =>
      symbols[Math.floor(Math.random()*symbols.length)]).join('');
    if (++ticks > 14) clearInterval(spin);
  }, 70);
});
</script>
{% endblock %}""",
    "roulette.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center">
<h1>🎯 Roulette</h1>
<p class="muted">Balance: <strong>{{ money(account.balance) }}</strong> ·
Red/Black pays 2x profit · Green 0 pays 35x · exact number pays 35x</p>
<div id="wheel" style="font-size:76px;margin:14px 0">🎯</div>
<p id="roulette-result" class="big"></p>
<form method="post" action="{{ url_for('roulette_spin') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Bet</label>
<input name="bet" type="number" min="1" value="{{ last_bet or 1000 }}" required>
<label>Pick</label>
<select name="pick">
<option value="red">🔴 Red</option>
<option value="black">⚫ Black</option>
<option value="green">🟢 Green (0)</option>
{% for n in range(37) %}<option value="{{ n }}">Number {{ n }}</option>{% endfor %}
</select>
<button type="submit">🎯 SPIN</button></form>
</div>
{% endblock %}""",
    "crash.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center">
<h1>📈 Crash</h1>
<p class="muted">Balance: <strong>{{ money(account.balance) }}</strong> ·
The multiplier climbs… cash out before it crashes!</p>
<div id="crash-mult" style="font-size:72px;font-weight:900;color:#ffd76a">
1.00x</div>
<p id="crash-result" class="big"></p>
<form id="crash-form" data-no-ajax="1" method="post" action="{{ url_for('crash_start') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Bet</label>
<input name="bet" type="number" min="1" value="{{ last_bet or 1000 }}" required>
<button type="submit" id="crash-btn">📈 START</button></form>
</div>
<script>
(function(){
  const form = document.getElementById('crash-form');
  const btn = document.getElementById('crash-btn');
  const multEl = document.getElementById('crash-mult');
  const resultEl = document.getElementById('crash-result');
  let running = false, startAt = 0, timer = null;
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const csrf = form.querySelector('[name=csrf_token]').value;
    if (!running) {
      const bet = form.querySelector('[name=bet]').value;
      const r = await fetch('{{ url_for("crash_start") }}', {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'csrf_token=' + encodeURIComponent(csrf)
          + '&bet=' + encodeURIComponent(bet),
      });
      const data = await r.json();
      if (!data.ok) { resultEl.textContent = data.error; return; }
      running = true; startAt = Date.now();
      btn.textContent = '💰 CASH OUT';
      resultEl.textContent = '';
      timer = setInterval(() => {
        const m = Math.exp((Date.now() - startAt) / 4000);
        multEl.textContent = m.toFixed(2) + 'x';
        multEl.style.color = m > 5 ? '#ff2e88' : '#ffd76a';
      }, 50);
    } else {
      clearInterval(timer); running = false;
      btn.textContent = '📈 START';
      const r = await fetch('{{ url_for("crash_cashout") }}', {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'csrf_token=' + encodeURIComponent(csrf),
      });
      const data = await r.json();
      multEl.textContent = data.multiplier.toFixed(2) + 'x';
      multEl.style.color = data.crashed ? '#ff4444' : '#39ff14';
      resultEl.textContent = data.message;
    }
  });
})();
</script>
{% endblock %}""",
    "scratch.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center">
<h1>🎟️ Scratch Cards</h1>
<p class="muted">Balance: <strong>{{ money(account.balance) }}</strong> ·
Match 3 symbols to win. The ☠️ ADMIN TICKET has a
<strong>0.000002%</strong> chance of making you an <strong>ADMIN</strong>.</p>
{% if card %}
<div style="display:grid;grid-template-columns:repeat(3,90px);gap:12px;
justify-content:center;margin:18px 0">
{% for symbol in card %}
<div class="scratch-cell" style="font-size:52px;background:linear-gradient(135deg,#2a2100,#8a6508);
border:2px solid #ffd76a;border-radius:14px;padding:16px;cursor:pointer"
data-symbol="{{ symbol }}">✨</div>
{% endfor %}
</div>
<p class="muted">Tap each square to scratch it off!</p>
<p id="scratch-result" class="big" style="display:none">{{ result }}</p>
<script>
let revealed = 0;
document.querySelectorAll('.scratch-cell').forEach(cell => {
  cell.addEventListener('click', () => {
    if (cell.dataset.done) return;
    cell.dataset.done = '1';
    cell.textContent = cell.dataset.symbol;
    cell.style.background = '#141414';
    if (++revealed === 9) {
      document.getElementById('scratch-result').style.display = 'block';
    }
  });
});
</script>
{% endif %}
<form method="post" action="{{ url_for('scratch_buy') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px;margin:14px 0">
{% for key, card_type in scratch_cards.items() %}
<label style="cursor:pointer;border:1px solid #4a3a10;border-radius:14px;padding:14px;background:#1a1608">
<input type="radio" name="card_type" value="{{ key }}"
 {{ 'checked' if key == (last_card or 'bronze') }} style="width:auto">
<br><strong>{{ card_type.label }}</strong>
<br>{{ money(card_type.cost) }}
<br><small class="muted">top prize {{ money(1000000 * card_type.mult) }}</small>
</label>
{% endfor %}
</div>
<button type="submit">🎟️ Buy &amp; scratch</button></form>
</div>
{% endblock %}""",
    "global_chat.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>💬 Global Chat</h1>
<div id="chat-box" style="max-height:55vh;overflow-y:auto">
{% for msg in chat %}
<p><a href="{{ url_for('view_profile', username=msg.sender) }}">
<strong>{{ msg.sender }}</strong></a>: {{ msg.text }}</p>
{% endfor %}
</div>
<form method="post" action="{{ url_for('global_chat_send') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input name="text" maxlength="300" placeholder="Say something…"
 autocomplete="off" required>
<button type="submit">Send</button></form>
</div>
<script>
const box = document.getElementById('chat-box');
box.scrollTop = box.scrollHeight;
setInterval(async () => {
  try {
    const r = await fetch('{{ url_for("global_chat_json") }}',
      {credentials: 'same-origin'});
    const data = await r.json();
    box.innerHTML = data.chat.map(m =>
      '<p><strong>' + m.sender.replace(/</g,'&lt;') + '</strong>: '
      + m.text.replace(/</g,'&lt;') + '</p>').join('');
    box.scrollTop = box.scrollHeight;
  } catch(e) {}
}, 3000);
</script>
{% endblock %}""",
    "tournament.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>🏆 Tournament</h1>
{% if tourney %}
<p>Prize pool: <strong>{{ money(tourney.prize) }}</strong> ·
Ends in <strong>{{ minutes_left }} min</strong> ·
Biggest profit since joining wins it all.</p>
<table><tr><th>Player</th><th>Profit</th></tr>
{% for row in standings %}
<tr><td>{{ row[0] }}</td><td>{{ money(row[1]) }}</td></tr>
{% endfor %}</table>
{% else %}
<p>No tournament running. Start one — 1 hour, biggest profit wins
the prize pool.</p>
{% endif %}
<form method="post" action="{{ url_for('tournament_join') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">{{ 'Join tournament' if tourney else '🏆 Start tournament' }}</button>
</form>
{% if tourney and minutes_left <= 0 %}
<form method="post" action="{{ url_for('tournament_claim') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<button type="submit">🏆 Claim prize (winner only)</button></form>
{% endif %}
</div>
{% endblock %}""",
    "bot_betting.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center">
<h1>🤖 Bet on Players</h1>
<p class="muted">Balance: <strong>{{ money(account.balance) }}</strong> ·
Pick who wins the showdown — pays 2x profit</p>
<p class="big">{{ matchup[0] }} 🆚 {{ matchup[1] }}</p>
{% if result %}<p class="big">{{ result }}</p>{% endif %}
<form method="post" action="{{ url_for('bot_betting_place') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="a" value="{{ matchup[0] }}">
<input type="hidden" name="b" value="{{ matchup[1] }}">
<label>Bet</label>
<input name="bet" type="number" min="1" value="{{ last_bet or 1000 }}" required>
<div class="row" style="justify-content:center">
<button name="pick" value="{{ matchup[0] }}" type="submit">
Bet on {{ matchup[0] }}</button>
<button name="pick" value="{{ matchup[1] }}" type="submit">
Bet on {{ matchup[1] }}</button>
</div></form>
</div>
{% endblock %}""",

    "mines.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center">
<h1>💣 Mines</h1>
<p class="muted">Balance: <strong>{{ money(account.balance) }}</strong> ·
5x5 grid, 3 bombs. Every safe tile raises your multiplier.</p>
<p id="mines-mult" class="big">1.00x</p>
<div id="mines-grid" style="display:grid;grid-template-columns:repeat(5,64px);
gap:8px;justify-content:center;margin:16px 0"></div>
<p id="mines-result" class="big"></p>
<form id="mines-form" data-no-ajax="1" method="post">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Bet</label>
<input name="bet" type="number" min="1" value="{{ last_bet or 1000 }}" required>
<button type="submit" id="mines-btn">💣 START</button></form>
</div>
<script>
(function(){
  const form = document.getElementById('mines-form');
  const btn = document.getElementById('mines-btn');
  const grid = document.getElementById('mines-grid');
  const multEl = document.getElementById('mines-mult');
  const resultEl = document.getElementById('mines-result');
  const csrf = form.querySelector('[name=csrf_token]').value;
  let playing = false;
  function draw(revealed, bombs){
    grid.innerHTML = '';
    for (let i = 0; i < 25; i++) {
      const cell = document.createElement('button');
      cell.type = 'button';
      cell.style.cssText = 'height:64px;font-size:28px;background:#1a1608;'
        + 'border:1px solid #4a3a10;border-radius:12px;color:#ffd76a';
      cell.textContent = bombs && bombs.includes(i) ? '💣'
        : revealed.includes(i) ? '💎' : '?';
      cell.onclick = () => reveal(i);
      grid.appendChild(cell);
    }
  }
  draw([], null);
  async function post(url, body){
    const r = await fetch(url, {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body: 'csrf_token=' + encodeURIComponent(csrf) + (body || '')});
    return r.json();
  }
  async function reveal(i){
    if (!playing) return;
    const data = await post('{{ url_for("mines_reveal") }}', '&tile=' + i);
    if (data.bomb) {
      playing = false; btn.textContent = '💣 START';
      draw(data.revealed, data.bombs);
      resultEl.textContent = data.message;
    } else {
      draw(data.revealed, null);
      multEl.textContent = data.multiplier.toFixed(2) + 'x';
    }
  }
  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (!playing) {
      const bet = form.querySelector('[name=bet]').value;
      const data = await post('{{ url_for("mines_start") }}',
        '&bet=' + encodeURIComponent(bet));
      if (!data.ok) { resultEl.textContent = data.error; return; }
      playing = true; btn.textContent = '💰 CASH OUT';
      resultEl.textContent = ''; multEl.textContent = '1.00x';
      draw([], null);
    } else {
      const data = await post('{{ url_for("mines_cashout") }}');
      playing = false; btn.textContent = '💣 START';
      draw(data.revealed, data.bombs);
      resultEl.textContent = data.message;
    }
  });
})();
</script>
{% endblock %}""",
    "simple_game.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="text-align:center">
<h1>{{ title }}</h1>
<p class="muted">Balance: <strong>{{ money(account.balance) }}</strong> ·
{{ blurb }}</p>
{% if result %}<p class="big">{{ result }}</p>{% endif %}
<form method="post" action="{{ action }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Bet</label>
<input name="bet" type="number" min="1" value="{{ last_bet or 1000 }}" required>
{{ extra|safe }}
<button type="submit">{{ button }}</button></form>
</div>
{% endblock %}""",
    "events.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>💥 The Heist</h1>
{% if heist and not heist.settled %}
<p>Vault HP: <strong>{{ money(heist.hp) }}</strong> / {{ money(heist.max_hp) }}
· Loot: <strong>{{ money(heist.loot) }}</strong> split by damage dealt.
Everyone attacks together — including the regulars.</p>
<div style="background:#222;border-radius:10px;height:26px;overflow:hidden">
<div style="height:100%;background:linear-gradient(90deg,#8a6508,#ffd76a);
width:{{ (100 * heist.hp / heist.max_hp)|round }}%"></div></div>
<table><tr><th>Attacker</th><th>Damage</th></tr>
{% for name, dmg in heist.damage.items()|sort(attribute='1', reverse=True) %}
<tr><td>{{ name }}</td><td>{{ money(dmg) }}</td></tr>{% endfor %}</table>
{% else %}<p>The vault is cracked open and empty… for now.</p>{% endif %}
<form method="post" action="{{ url_for('event_attack', key='heist') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Attack with ($ = damage)</label>
<input name="bet" type="number" min="1" value="10000" required>
<button type="submit">💥 Attack the vault</button></form></div>

<div class="card"><h1>👹 Boss Fight</h1>
{% if boss and not boss.settled %}
<p>Boss HP: <strong>{{ money(boss.hp) }}</strong> / {{ money(boss.max_hp) }}
· Prize: <strong>{{ money(boss.loot) }}</strong> to whoever deals the
most damage.</p>
<div style="background:#222;border-radius:10px;height:26px;overflow:hidden">
<div style="height:100%;background:linear-gradient(90deg,#5a0e14,#ff2e88);
width:{{ (100 * boss.hp / boss.max_hp)|round }}%"></div></div>
<table><tr><th>Fighter</th><th>Damage</th></tr>
{% for name, dmg in boss.damage.items()|sort(attribute='1', reverse=True) %}
<tr><td>{{ name }}</td><td>{{ money(dmg) }}</td></tr>{% endfor %}</table>
{% else %}<p>The boss is dead… another will rise.</p>{% endif %}
<form method="post" action="{{ url_for('event_attack', key='boss') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Attack with ($ = damage)</label>
<input name="bet" type="number" min="1" value="10000" required>
<button type="submit">👹 Attack the boss</button></form></div>
{% endblock %}""",
    "clans.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>🛡️ Clans</h1>
{% if account.clan %}<p>You're in <strong>{{ account.clan }}</strong>.</p>
{% endif %}
<table><tr><th>Clan</th><th>Members</th><th>Clan bank</th><th></th></tr>
{% for clan in clans %}
<tr><td><strong>{{ clan.name }}</strong></td>
<td>{{ clan.members|length }}</td><td>{{ money(clan.bank) }}</td>
<td><form method="post" action="{{ url_for('clan_join') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="clan" value="{{ clan.name }}">
<button type="submit" class="secondary">Join</button></form></td></tr>
{% endfor %}</table>
<h3>Create a clan ($100,000)</h3>
<form method="post" action="{{ url_for('clan_create') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input name="name" maxlength="24" placeholder="Clan name" required>
<button type="submit">🛡️ Create clan</button></form>
<h3>Donate to clan bank</h3>
<form method="post" action="{{ url_for('clan_donate') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input name="amount" type="number" min="1" required>
<button type="submit">Donate</button></form>
</div>
{% endblock %}""",
    "market.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>🏪 Trading Market</h1>
<p class="muted">Buy and sell V-Bucks cards and Pirate Tokens.</p>
<table><tr><th>Item</th><th>Seller</th><th>Price</th><th></th></tr>
{% for listing in listings %}
<tr><td>{{ listing.label }}</td><td>{{ listing.seller }}</td>
<td>{{ money(listing.price) }}</td>
<td>{% if listing.seller != account.username %}
<form method="post" action="{{ url_for('market_buy') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="listing_id" value="{{ listing.id }}">
<button type="submit">Buy</button></form>{% endif %}</td></tr>
{% endfor %}</table>
<h3>Sell something</h3>
<form method="post" action="{{ url_for('market_sell') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<select name="item">
<option value="pirate_token">🏴‍☠️ Pirate Token (you have {{ account.pirate_tokens or 0 }})</option>
{% for card in account.vbuck_cards or [] %}
<option value="vbuck:{{ card.amount }}">🎴 {{ card.amount }} V-Bucks Card</option>
{% endfor %}
</select>
<label>Price</label>
<input name="price" type="number" min="1" required>
<button type="submit">List for sale</button></form>
</div>
{% endblock %}""",
    "pets.html": """{% extends "base.html" %}{% block content %}
<div class="card"><h1>🦇 Pets</h1>
{% if account.pet %}<p class="big">{{ account.pet }}</p>
<p>Your pet is level {{ level }} — it levels up with you and shows
on your profile.</p>{% endif %}
<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:12px">
{% for pet, price in pets.items() %}
<form method="post" action="{{ url_for('buy_pet') }}"
 style="border:1px solid #4a3a10;border-radius:14px;padding:14px;text-align:center;background:#1a1608">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="pet" value="{{ pet }}">
<div style="font-size:52px">{{ pet }}</div>
<button type="submit">{{ money(price) }}</button></form>
{% endfor %}</div></div>
<div class="card"><h1>🎫 Season Pass</h1>
<p>Your XP: <strong>{{ account.xp or 0 }}</strong> · Claim rewards as
you climb the tiers.</p>
{% for tier in tiers %}
<p>{{ '✅' if tier[0] in account.season_claimed else '⬜' }}
<strong>Tier {{ tier[0] }}</strong> — {{ tier[1] }} XP ·
{{ money(tier[2]) }}
{% if tier[0] not in account.season_claimed and (account.xp or 0) >= tier[1] %}
<form method="post" action="{{ url_for('season_claim') }}"
 style="display:inline">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<input type="hidden" name="tier" value="{{ tier[0] }}">
<button type="submit">Claim</button></form>{% endif %}</p>
{% endfor %}</div>
{% endblock %}""",
    "profile.html": """{% extends "base.html" %}{% block content %}
<div class="card" style="padding:0;overflow:hidden">
 <div style="height:130px;background:{{ banner_css }}"></div>
 <div style="padding:0 22px 22px">
  <div style="margin-top:-45px">{{ avatar_html(profile, 96)|safe }}</div>
  <h1>{% if profile.vip %}👑 {% endif %}{{ profile.display_name or profile.username }}</h1>
  <p class="muted">@{{ profile.username }} · friend code
   <strong style="letter-spacing:3px">{{ profile.friend_code }}</strong>
   · {{ '🟢 online now' if online else last_online }}</p>
  {% if profile.bio %}<p>{{ profile.bio }}</p>{% endif %}
  <div class="stat-chips">
   <span class="chip">💰 {{ money(profile.balance) }}</span>
   <span class="chip">{{ '✨ GODLY · 50,000x payouts' if profile.godly else ('👑 VIP' if profile.vip else 'Regular') }}</span>
   <span class="chip">🔥 {{ profile.win_streak or 0 }} win streak
    (best {{ profile.best_win_streak or 0 }})</span>
   {% if profile.favorite %}<span class="chip">🎸 {{ profile.favorite }}</span>{% endif %}
   <span class="chip">🏴‍☠️ {{ profile.pirate_tokens or 0 }} Pirate Tokens</span>
   <span class="chip">⬆️ Level {{ level }}{% if profile.prestige %} · 🌟 Prestige {{ profile.prestige }}{% endif %}</span>
   <span class="chip">🏆 {{ profile.achievements|length }} achievements</span>
   {% if profile.pet %}<span class="chip">{{ profile.pet }} pet · Lv {{ level }}</span>{% endif %}
   {% if profile.clan %}<span class="chip">🛡️ {{ profile.clan }}</span>{% endif %}
  </div>
 </div>
</div>
<div class="card"><h2>🏆 Trophy room</h2>
<p>Biggest win: <strong>{{ money(profile.biggest_win or 0) }}</strong> ·
Best streak: <strong>{{ profile.best_win_streak or 0 }}</strong> ·
Games won: <strong>{{ profile.stats.get('wins', 0) if profile.stats else 0 }}</strong> ·
Achievements: <strong>{{ profile.achievements|length }}</strong></p>
<p class="muted">Your referral code is your friend code
<strong>{{ profile.friend_code }}</strong> — friends who join with it
get you both $100,000.</p></div>
{% if is_me %}
<div class="card"><h2>✏️ Customize your profile</h2>
<form method="post" action="{{ url_for('profile_save') }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<label>Display name</label>
<input name="display_name" maxlength="30" value="{{ profile.display_name }}"
 placeholder="{{ profile.username }}">
<label>Bio</label>
<input name="bio" maxlength="140" value="{{ profile.bio }}"
 placeholder="emo never dies 🖤">
<label>Favorite band / song</label>
<input name="favorite" maxlength="60" value="{{ profile.favorite }}"
 placeholder="Tool — Lateralus">
<label>Banner</label>
<select name="banner">
{% for key in banners %}
<option value="{{ key }}" {{ 'selected' if profile.banner == key }}>
{{ key.replace('-', ' ').title() }}</option>
{% endfor %}
</select>
<label>Profile frame</label>
<select name="frame">
{% for key in frames %}
<option value="{{ key }}" {{ 'selected' if profile.frame == key }}>
{{ key.title() }} frame</option>
{% endfor %}
</select>
<label>Card back</label>
<select name="card_back">
{% for key in card_backs %}
<option value="{{ key }}" {{ 'selected' if profile.card_back == key }}>
{{ key.replace('-', ' ').title() }}</option>
{% endfor %}
</select>
<label>Profile picture</label>
<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(92px,1fr));gap:12px;margin:10px 0">
{% for preset in presets %}
<label style="text-align:center;cursor:pointer;font-size:12px">
<input type="radio" name="avatar" value="{{ preset.id }}"
 {{ 'checked' if profile.avatar == preset.id }} style="width:auto">
<br>{{ avatar_html({'avatar': preset.id}, 64)|safe }}
<br>{{ preset.label }}</label>
{% endfor %}
</div>
<button type="submit">Save profile</button>
</form></div>
{% endif %}
{% endblock %}""",
    "wheel.html": """{% extends "base.html" %}{% block content %}
<style>
 [id="wheel-wrap"]{position:relative;width:min(420px,92vw);margin:10px auto}
 [id="wheel"]{width:100%;aspect-ratio:1;border-radius:50%;
  box-shadow:0 18px 50px rgba(0,0,0,.45),inset 0 0 0 10px #b8860b;
  transition:transform 5.2s cubic-bezier(.12,.8,.08,1)}
 [id="wheel-pointer"]{position:absolute;top:-8px;left:50%;transform:translateX(-50%);
  font-size:42px;z-index:2;text-shadow:0 3px 8px rgba(0,0,0,.5)}
 [id="jackpot-amount"]{font-size:52px;font-weight:900;color:#b8860b;letter-spacing:-1px}
 @media (max-width:560px){[id="jackpot-amount"]{font-size:38px}}
</style>
<div class="card" style="text-align:center">
<h1>🎡 Jackpot Wheel</h1>
<p class="muted">The jackpot is always going up. One spin costs
<strong>{{ money(cost) }}</strong> and adds to the pot.</p>
<div id="jackpot-amount">{{ money(jackpot) }}</div>
<p>Balance: <strong id="wheel-balance">{{ money(account.balance) }}</strong>
{% if account.force_win %} · <span class="vip">👑 FORCE WIN ON</span>{% endif %}</p>
<div id="wheel-wrap">
 <div id="wheel-pointer">▼</div>
 <canvas id="wheel" width="640" height="640"></canvas>
</div>
<button id="spin-btn" style="font-size:20px;padding:16px 36px">
🎡 Spin for {{ money(cost) }}</button>
<p id="wheel-result" class="big"></p>
<p class="muted">Jackpot chance is… extremely rigged. Good luck.</p>
</div>
{% if history %}
<div class="card"><h2>🏆 Jackpot winners</h2>
{% for entry in history|reverse %}<p>{{ entry }}</p>{% endfor %}</div>
{% endif %}
<script>
const CSRF = {{ csrf_token()|tojson }};
let jackpot = {{ jackpot|tojson }};
const growth = {{ growth|tojson }};
const jackpotEl = document.getElementById('jackpot-amount');
const resultEl = document.getElementById('wheel-result');
const balanceEl = document.getElementById('wheel-balance');
const spinBtn = document.getElementById('spin-btn');
const canvas = document.getElementById('wheel');
const ctx = canvas.getContext('2d');
const SEGMENTS = [
  {label:'JACKPOT', color:'#ffd76a', text:'#7a5200'},
  {label:'$0', color:'#315c4d'}, {label:'$0', color:'#0d4a34'},
  {label:'$1K', color:'#7b2ff7'}, {label:'$0', color:'#315c4d'},
  {label:'$2.5K', color:'#00a2c2'}, {label:'$0', color:'#0d4a34'},
  {label:'$5K', color:'#c1121f'}, {label:'$0', color:'#315c4d'},
  {label:'$0', color:'#0d4a34'}, {label:'$25K', color:'#e36414'},
  {label:'$0', color:'#315c4d'},
];
function fmt(n){return '$'+Number(n).toLocaleString(undefined,
  {minimumFractionDigits:2,maximumFractionDigits:2});}
function drawWheel(){
  const cx=320, cy=320, r=312, step=2*Math.PI/SEGMENTS.length;
  SEGMENTS.forEach((seg,i)=>{
    const start=-Math.PI/2 + i*step, end=start+step;
    ctx.beginPath(); ctx.moveTo(cx,cy);
    ctx.arc(cx,cy,r,start,end); ctx.closePath();
    ctx.fillStyle=seg.color; ctx.fill();
    ctx.strokeStyle='rgba(255,255,255,.75)'; ctx.lineWidth=3; ctx.stroke();
    ctx.save(); ctx.translate(cx,cy); ctx.rotate(start+step/2);
    ctx.textAlign='right'; ctx.fillStyle=seg.text||'#fff';
    ctx.font='800 '+(seg.label==='JACKPOT'?'27px':'30px')+' system-ui';
    ctx.fillText(seg.label, r-22, 10); ctx.restore();
  });
  ctx.beginPath(); ctx.arc(cx,cy,58,0,2*Math.PI);
  ctx.fillStyle='#06231a'; ctx.fill();
  ctx.strokeStyle='#ffd76a'; ctx.lineWidth=5; ctx.stroke();
  ctx.fillStyle='#ffd76a'; ctx.font='900 34px system-ui';
  ctx.textAlign='center'; ctx.fillText('🎡',cx,cy+12);
}
drawWheel();
setInterval(()=>{ jackpot += growth/4; jackpotEl.textContent = fmt(jackpot); },250);
setInterval(async()=>{
  try{
    const r=await fetch('/wheel/jackpot.json'); const d=await r.json();
    jackpot=d.jackpot; jackpotEl.textContent=fmt(jackpot);
  }catch(e){}
},5000);
let rotation=0;
spinBtn.addEventListener('click', async()=>{
  spinBtn.disabled=true; resultEl.textContent='';
  const body=new FormData(); body.append('csrf_token',CSRF);
  let data=null;
  try{
    const r=await fetch("{{ url_for('wheel_spin') }}",{method:'POST',body});
    data=await r.json();
    if(!r.ok) throw new Error(data.error||'failed');
  }catch(e){
    resultEl.textContent=e.message||'Something went wrong';
    spinBtn.disabled=false; return;
  }
  const step=360/SEGMENTS.length;
  const target=360 - (data.segment*step + step/2);
  rotation += 360*7 + ((target - (rotation%360)) + 360)%360;
  canvas.style.transform='rotate('+rotation+'deg)';
  setTimeout(()=>{
    jackpot=data.jackpot; jackpotEl.textContent=fmt(jackpot);
    balanceEl.textContent=fmt(data.balance);
    resultEl.textContent=data.jackpot_won
      ? '🏆🎉 JACKPOT!!! You won '+fmt(data.prize)+'!!!'
      : (data.prize>0 ? 'You won '+fmt(data.prize) : 'So close… $0. Spin again?');
    spinBtn.disabled=false;
  },5350);
});
</script>
{% endblock %}""",
}

def all_avatar_presets():
    presets = list(AVATAR_PRESETS)
    seen = set()
    for track in MUSIC_TRACKS:
        key = (track["artist"], track["album"])
        if key in seen or not track.get("art"):
            continue
        seen.add(key)
        slug = re.sub(r"[^a-z0-9]+", "-",
                      f"{track['artist']}-{track['album']}".lower()).strip("-")
        presets.append({
            "id": f"band-{slug}",
            "label": f"{track['artist']} — {track['album']}",
            "img": track["art"],
        })
    return presets


def avatar_preset(avatar_id):
    for preset in all_avatar_presets():
        if preset["id"] == avatar_id:
            return preset
    return AVATAR_PRESETS[0]


def avatar_html(account, size=40):
    preset = avatar_preset((account or {}).get("avatar", ""))
    frame = PROFILE_FRAMES.get(
        (account or {}).get("frame", "gold"), PROFILE_FRAMES["gold"]
    )
    style = (
        f"width:{size}px;height:{size}px;border-radius:50%;"
        "display:inline-flex;align-items:center;justify-content:center;"
        f"font-size:{int(size * 0.55)}px;flex:none;overflow:hidden;"
        f"border:2px solid #d9a521;vertical-align:middle;"
        f"box-shadow:{frame};"
    )
    if preset.get("img"):
        return (
            f'<img src="{preset["img"]}" alt="pfp" '
            f'style="{style}object-fit:cover">'
        )
    return (
        f'<span style="{style}background:{preset.get("bg", "#222")}">'
        f'{preset.get("emoji", "🖤")}</span>'
    )


app.jinja_env.globals["avatar_html"] = avatar_html


@app.context_processor
def inject_golden():
    state = _CURRENT_STATE.get("state") or {}
    abuse = state.get("admin_abuse") or {}
    username = session.get("username")
    show_abuse = bool(
        abuse.get("active") and username
        and username not in abuse.get("claimed", [])
        and username in state.get("accounts", {})
    )
    return {"golden": golden_hour_active(state),
            "admin_abuse": abuse if show_abuse else None,
            "abuse_10x": time.time() < float(
                state.get("abuse_10x_until") or 0),
            "abuse_surge": time.time() < float(
                state.get("abuse_surge_until") or 0),
            "abuse_free": time.time() < float(
                state.get("abuse_free_until") or 0)}
app.jinja_loader = DictLoader(TEMPLATES)


@app.context_processor
def inject_music():
    return {"music_tracks": MUSIC_TRACKS}
app.jinja_env.globals.update(money=money, hand_value=hand_value)


@app.context_processor
def inject_csrf():
    return {"csrf_token": lambda: session.setdefault("csrf_token", secrets.token_hex(16))}


@app.before_request
def refresh_presence():
    """Keep last_seen fresh (at most one write per minute per session)."""
    username = session.get("username")
    if not username or request.path == "/healthz":
        return
    now = time.time()
    if now - float(session.get("presence_written") or 0) < 60:
        return
    session["presence_written"] = now
    try:
        with state_transaction() as state:
            canonical = find_username(state, username)
            if canonical:
                state["accounts"][canonical]["last_seen"] = now
    except Exception:
        app.logger.exception("Could not refresh presence")


_SERVER_STATUS_CACHE = {"online": True, "message": "", "checked": 0}


def server_status():
    now = time.time()
    if now - _SERVER_STATUS_CACHE["checked"] > 5:
        try:
            state = read_state()
            _SERVER_STATUS_CACHE["online"] = bool(
                state.get("server_online", True)
            )
            _SERVER_STATUS_CACHE["message"] = state.get(
                "server_message", ""
            )
        except Exception:
            app.logger.exception("Could not read server status")
        _SERVER_STATUS_CACHE["checked"] = now
    return _SERVER_STATUS_CACHE


@app.before_request
def maintenance_gate():
    if not session.get("username") or session.get("is_admin"):
        return
    if request.path in ("/logout", "/switch-account", "/online.json",
                        "/server-status.json", "/healthz", "/login",
                        "/register"):
        return
    if request.path.startswith("/poker/table/") \
            and request.path.endswith("/state"):
        return  # route itself returns the server_off JSON
    status = server_status()
    if not status["online"]:
        return (
            render_template(
                "maintenance.html",
                message=status["message"]
                or "The casino is down for maintenance. Check back soon!",
                username=session.get("username"),
            ),
            503,
        )


@app.before_request
def csrf_protect():
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400, "Invalid CSRF token. Reload the page and try again.")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("username"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def current_account(state):
    username = session.get("username")
    if not username:
        return None, None
    canonical = find_username(state, username)
    if canonical is None:
        return None, None
    return canonical, state["accounts"][canonical]


# =====================================================
# ROUTES: AUTH
# =====================================================

@app.get("/healthz")
def healthz():
    with state_transaction() as state:
        accounts = len(state["accounts"])
    return {"ok": True, "accounts": accounts}


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not USERNAME_RE.match(username):
            flash("Username must be 3-24 characters: letters, numbers, _ . -", "error")
        elif username.lower() == "admin":
            flash("That username is reserved.", "error")
        elif len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
        else:
            with state_transaction() as state:
                if find_username(state, username):
                    flash("That username already exists.", "error")
                else:
                    state["accounts"][username] = default_account(
                        username, hash_password(password)
                    )
                    assign_friend_codes(state)
                    ref_code = request.form.get(
                        "referral", "").strip()
                    if ref_code:
                        for other_name, other in \
                                state["accounts"].items():
                            if other.get("friend_code") == ref_code \
                                    and other_name != username:
                                state["accounts"][username][
                                    "balance"] += 100000
                                other["balance"] = round(
                                    other["balance"] + 100000, 2)
                                state["accounts"][username][
                                    "referred_by"] = other_name
                                state["messages"].append({
                                    "sender": "ADMIN",
                                    "recipient": other_name,
                                    "message": f"🎁 {username} joined "
                                               "with your referral "
                                               "code! +$100,000",
                                    "ts": time.time(),
                                })
                                break
                    session["username"] = username
                    session["is_admin"] = False
                    flash("Account created! Starting balance: $1,000")
                    return redirect(url_for("index"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        entered = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with state_transaction() as state:
            username = find_username(state, entered)
            if username is None:
                flash("Account not found.", "error")
            else:
                account = state["accounts"][username]
                if account.get("banned"):
                    flash("This account is banned.", "error")
                elif account.get("must_reset_password"):
                    flash(
                        "This legacy account's password was locked for security "
                        "(its old hash was public). Log in as ADMIN with the "
                        "ADMIN_PASSWORD you set on Render, then reset this "
                        "account's password in the Admin Panel.",
                        "error",
                    )
                elif not verify_password(password, account.get("password", "")):
                    flash("Incorrect password.", "error")
                else:
                    notice = account.get("vip_revocation_notice", "")
                    if notice:
                        flash(notice)
                        account["vip_revocation_notice"] = ""
                    for reward in claim_login_rewards(account):
                        flash(reward)
                    account["last_login"] = str(date.today())
                    session["username"] = username
                    session["is_admin"] = bool(account.get("admin"))
                    session["card_back"] = account.get(
                        "card_back", "classic"
                    )
                    session["presence"] = account.get(
                        "presence", "auto"
                    )
                    flash(f"Welcome, {username}!")
                    return redirect(url_for("index"))
    return render_template("login.html")


@app.post("/switch-account")
def switch_account():
    session.clear()
    flash("Pick an account to log in as.")
    return redirect(url_for("login"))


@app.post("/logout")
def logout():
    session.pop("username", None)
    session.pop("is_admin", None)
    return redirect(url_for("login"))


@app.get("/")
@login_required
def index():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        leaderboard = sorted(
            state["accounts"].items(),
            key=lambda item: item[1].get("balance", 0),
            reverse=True,
        )[:10]
        return render_template(
            "dashboard.html",
            account=account,
            powerups=POWERUPS,
            vip_price=VIP_PRICE,
            leaderboard=leaderboard,
            loan_amount=LOAN_AMOUNT,
            loan_interest=LOAN_INTEREST,
            milestone_wins=int(state.get("community_wins") or 0),
            milestone_goal=COMMUNITY_MILESTONE_WINS,
            milestone_claimed=bool(state.get("milestone_claimed")),
            pirate_token_image=PIRATE_TOKEN_IMAGE,
            pirate_token_value=PIRATE_TOKEN_VALUE,
            friends=[
                name for name in account.get("friends", [])
                if name in state["accounts"]
            ],
            godly_price=GODLY_PRICE,
            level=player_level(account),
            daily_rewards=DAILY_REWARDS,
            achievements=ACHIEVEMENTS,
            prestige_price=PRESTIGE_PRICE,
            community_pool=float(state.get("community_pool") or 0),
            community_max=COMMUNITY_POOL_MAX_PER_PERSON,
            community_claimed=float(
                (state.get("community_claims") or {}).get(username, 0)
            ),
        )


@app.post("/change-password")
@login_required
def change_password():
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    if len(new) < 6:
        flash("New password must be at least 6 characters.", "error")
        return redirect(url_for("index"))
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if not verify_password(current, account.get("password", "")):
            flash("Current password is incorrect.", "error")
        else:
            account["password"] = hash_password(new)
            account["must_reset_password"] = False
            flash("Password changed.")
    return redirect(url_for("index"))


# =====================================================
# ROUTES: BLACKJACK
# =====================================================

@app.get("/blackjack")
@login_required
def blackjack():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        game = state["games"].get(username)
        return render_template(
            "blackjack.html",
            account=account,
            game=game,
            powerups=POWERUPS,
            vip_table=bool(game and game.get("vip_table")),
            is_saturday=date.today().weekday() == VIP_EVENT_WEEKDAY,
        )


@app.post("/blackjack/start")
@login_required
def blackjack_start():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        existing = state["games"].get(username)
        if existing and existing.get("phase") == "player":
            flash("Finish your current hand first.", "error")
            return redirect(url_for("blackjack"))

        vip_table = request.form.get("vip_table") == "1"
        if vip_table and not account.get("vip"):
            flash("The Royal VIP table is for VIP members only.", "error")
            return redirect(url_for("blackjack"))
        try:
            bet = float(request.form.get("bet", ""))
        except ValueError:
            flash("Invalid bet.", "error")
            return redirect(url_for("blackjack"))
        minimum = 500 if vip_table else 0.01
        if bet < minimum or bet > account["balance"]:
            flash("Invalid bet amount.", "error")
            return redirect(url_for("blackjack"))

        selected = [
            item_id for item_id in request.form.getlist("powerups")
            if item_id in POWERUPS
            and account["inventory"].get(item_id, 0) > 0
            and (account.get("vip") or not POWERUPS[item_id]["vip_only"])
        ]
        flags = {item_id: True for item_id in selected}
        if flags.get("royal_freeze"):
            flags["dealer_freeze"] = True

        account["balance"] -= bet
        deck = create_deck()
        player = [deck.pop(), deck.pop()]
        dealer = [deck.pop(), deck.pop()]
        notes = []

        # Consume start-of-hand power-ups (bust saves are consumed only if used).
        for item_id in ("double_profit", "dealer_freeze", "royal_double", "royal_freeze"):
            if item_id in selected:
                account["inventory"][item_id] -= 1
                notes.append(f"{POWERUPS[item_id]['name']} activated!")
        if flags.get("extra_card") and deck:
            extra = deck[-1]
            if hand_value(player + [extra]) <= 21:
                player.append(deck.pop())
                account["inventory"]["extra_card"] -= 1
                notes.append("Extra Card activated!")
            else:
                flags.pop("extra_card", None)
                notes.append("Extra Card not used — it would have busted you.")

        state["games"][username] = {
            "deck": deck,
            "player": player,
            "dealer": dealer,
            "bet": bet,
            "vip_table": vip_table,
            "flags": flags,
            "notes": notes,
            "phase": "player",
            "result": "",
            "actions": 0,
        }
        if hand_value(player) >= 21:
            settle_game(state, username)
    return redirect(url_for("blackjack"))


@app.post("/blackjack/action")
@login_required
def blackjack_action():
    action = request.form.get("action", "")
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        game = state["games"].get(username)
        if not game or game.get("phase") != "player":
            flash("No active hand. Place a bet to start.", "error")
            return redirect(url_for("blackjack"))

        if action == "hit":
            if game["deck"]:
                game["player"].append(game["deck"].pop())
            game["actions"] += 1
            if hand_value(game["player"]) > 21:
                try_bust_save(state, username)
                settle_game(state, username)
            elif hand_value(game["player"]) == 21:
                settle_game(state, username)
        elif action == "double":
            if game.get("actions", 0) != 0 or len(game["player"]) != 2:
                flash("You can only double on your first action.", "error")
            elif account["balance"] < game["bet"]:
                flash("Not enough money to double.", "error")
            else:
                account["balance"] -= game["bet"]
                game["bet"] *= 2
                if game["deck"]:
                    game["player"].append(game["deck"].pop())
                game["actions"] += 1
                if hand_value(game["player"]) > 21:
                    try_bust_save(state, username)
                settle_game(state, username)
        elif action == "stand":
            settle_game(state, username)
        else:
            flash("Invalid choice.", "error")
    return redirect(url_for("blackjack"))


@app.post("/blackjack/clear")
@login_required
def blackjack_clear():
    with state_transaction() as state:
        username, account = current_account(state)
        if username:
            game = state["games"].get(username)
            if game and game.get("phase") == "done":
                del state["games"][username]
    return redirect(url_for("blackjack"))


# =====================================================
# ROUTES: SHOP / VIP
# =====================================================

@app.get("/shop")
@login_required
def shop():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        today = str(date.today())
        purchased = account.get("shop_purchases", {}).get(today, [])
        return render_template(
            "shop.html",
            account=account,
            powerups=POWERUPS,
            daily_items=daily_shop_items(account),
            purchased_today=purchased,
            price=shop_price,
        )


@app.post("/shop/buy/<item_id>")
@login_required
def shop_buy(item_id):
    if item_id not in POWERUPS:
        abort(404)
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        today = str(date.today())
        if item_id not in daily_shop_items(account):
            flash("That item is not in today's shop.", "error")
        elif POWERUPS[item_id]["vip_only"] and not account.get("vip"):
            flash("This power-up is exclusive to VIP members.", "error")
        else:
            purchases = account.setdefault("shop_purchases", {}).setdefault(today, [])
            price = shop_price(account, item_id)
            if item_id in purchases:
                flash("You already purchased this today.", "error")
            elif account["balance"] < price:
                flash("You do not have enough money.", "error")
            else:
                account["balance"] -= price
                account["inventory"][item_id] = account["inventory"].get(item_id, 0) + 1
                purchases.append(item_id)
                flash(f"You purchased {POWERUPS[item_id]['name']} for {money(price)}!")
    return redirect(url_for("shop"))


@app.post("/vip/buy")
@login_required
def buy_vip():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if account.get("vip"):
            flash("You already have VIP.")
        elif account["balance"] < VIP_PRICE:
            flash("You cannot afford VIP yet.", "error")
        else:
            account["balance"] -= VIP_PRICE
            account["balance"] += VIP_PURCHASE_BONUS
            account["vip"] = True
            account["vip_purchase_date"] = str(date.today())
            account["vip_refund_date"] = ""
            account["vip_refund_used"] = False
            flash(
                "👑 CONGRATULATIONS! YOU ARE NOW ROYAL VIP! "
                f"Purchase bonus added: {money(VIP_PURCHASE_BONUS)}"
            )
    return redirect(url_for("index"))


@app.post("/vip/mystery")
@login_required
def vip_mystery():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        today = str(date.today())
        if not account.get("vip"):
            flash("VIP members only.", "error")
        elif account.get("vip_mystery_date") == today:
            flash("You already claimed today's VIP mystery reward.", "error")
        else:
            account["vip_mystery_date"] = today
            if random.choice(["cash", "cash", "powerup"]) == "cash":
                reward = random.choice([500, 1000, 1500, 2500, 5000])
                account["balance"] += reward
                flash(f"👑 VIP MYSTERY REWARD: {money(reward)} added!")
            else:
                reward_id = random.choice(
                    ["royal_double", "royal_freeze", "royal_rescue"]
                )
                account["inventory"][reward_id] = (
                    account["inventory"].get(reward_id, 0) + 1
                )
                flash(f"👑 VIP MYSTERY REWARD: {POWERUPS[reward_id]['name']}!")
    return redirect(url_for("index"))



# =====================================================
# ROUTES: FRIENDS + 3 CARD POKER
# =====================================================

def _friends_view(state, username, account):
    friends = []
    for name in account.get("friends", []):
        other = state["accounts"].get(name)
        if other:
            friends.append({
                "username": name,
                "vip": bool(other.get("vip")),
                "online": is_online(other),
                "last_online": last_online_text(other),
                "win_streak": int(other.get("win_streak") or 0),
            })
    friends.sort(key=lambda f: (not f["online"], f["username"].lower()))
    invites = [
        table for table in state["tables"].values()
        if username in table.get("invited", [])
    ]
    my_tables = [
        table for table in state["tables"].values()
        if username in table.get("players", [])
    ]
    return friends, invites, my_tables


@app.post("/admin/force-win")
@login_required
def admin_force_win():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if not account.get("admin"):
            abort(403)
        account["force_win"] = not account.get("force_win")
        flash(
            "👑 Force Win is now "
            + ("ON — you win every game you play!" if account["force_win"]
               else "OFF.")
        )
    return redirect(url_for("index"))


@app.post("/loan/take")
@login_required
def loan_take():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if account["balance"] > 0:
            flash(
                "Loans are only for when you have no money — your "
                f"balance is {money(account['balance'])}.",
                "error",
            )
        else:
            owed = round(LOAN_AMOUNT * (1 + LOAN_INTEREST), 2)
            account["balance"] = round(account["balance"] + LOAN_AMOUNT, 2)
            account["loan_debt"] = round(
                float(account.get("loan_debt") or 0) + owed, 2
            )
            account["loans_taken"] = int(account.get("loans_taken") or 0) + 1
            flash(
                f"🏦 Loan approved: +{money(LOAN_AMOUNT)}. "
                f"You now owe {money(account['loan_debt'])}."
            )
    return redirect(url_for("index"))


@app.post("/loan/repay")
@login_required
def loan_repay():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        debt = float(account.get("loan_debt") or 0)
        try:
            amount = round(float(request.form.get("amount") or 0), 2)
        except ValueError:
            amount = 0
        if debt <= 0:
            flash("You don't owe anything.", "error")
        elif amount <= 0 or amount > account["balance"]:
            flash("Enter an amount you can afford.", "error")
        else:
            paid = min(amount, debt)
            account["balance"] = round(account["balance"] - paid, 2)
            account["loan_debt"] = round(debt - paid, 2)
            flash(
                f"Repaid {money(paid)}."
                + (" Loan fully paid off! 🎉"
                   if account["loan_debt"] <= 0
                   else f" Still owe {money(account['loan_debt'])}.")
            )
    return redirect(url_for("index"))


@app.get("/server-status.json")
def server_status_json():
    status = server_status()
    return jsonify({
        "online": status["online"],
        "message": status["message"],
    })


@app.get("/online.json")
def online_count():
    with state_transaction() as state:
        if not state.get("server_online", True):
            return jsonify({
                "online": 0, "players_online": 0, "bots_online": 0,
                "total": len(state["accounts"]), "server_online": False,
            })
        accounts = state["accounts"].values()
        online = [a for a in accounts if is_online(a)]
        return jsonify({
            "online": len(online),
            "players_online": sum(1 for a in online if not a.get("bot")),
            "bots_online": sum(1 for a in online if a.get("bot")),
            "total": len(state["accounts"]),
        })


@app.post("/community-pool/claim")
@login_required
def community_pool_claim():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        try:
            amount = float(request.form.get("amount") or 0)
        except ValueError:
            amount = 0
        pool = float(state.get("community_pool") or 0)
        claims = state.setdefault("community_claims", {})
        claimed = float(claims.get(username, 0))
        allowed = min(
            amount, pool, COMMUNITY_POOL_MAX_PER_PERSON - claimed
        )
        if allowed <= 0:
            flash(
                "Nothing to take — the pool is empty or you've hit "
                f"your {money(COMMUNITY_POOL_MAX_PER_PERSON)} max.",
                "error",
            )
            return redirect(url_for("index"))
        allowed = round(allowed, 2)
        account["balance"] = round(account["balance"] + allowed, 2)
        state["community_pool"] = round(pool - allowed, 2)
        claims[username] = round(claimed + allowed, 2)
        if state["community_pool"] <= 0:
            state["community_pool"] = 0
            state["community_claims"] = {}
            flash(
                f"💰 You took {money(allowed)} — that emptied the "
                "community pool!"
            )
        else:
            flash(f"💰 You took {money(allowed)} from the community pool!")
    return redirect(url_for("index"))


@app.get("/stats.json")
def live_stats():
    with state_transaction() as state:
        if not state.get("server_online", True):
            return jsonify({"online": 0, "server_online": False})
        accounts = state["accounts"]
        online = sum(1 for a in accounts.values() if is_online(a))
        leaderboard = sorted(
            accounts.items(),
            key=lambda item: item[1].get("balance", 0),
            reverse=True,
        )[:10]
        username = session.get("username")
        account = accounts.get(username) if username else None
        return jsonify({
            "online": online,
            "total": len(accounts),
            "jackpot": current_jackpot(state),
            "community_pool": float(state.get("community_pool") or 0),
            "community_wins": int(state.get("community_wins") or 0),
            "milestone_goal": COMMUNITY_MILESTONE_WINS,
            "balance": account["balance"] if account else None,
            "leaderboard": [
                {
                    "name": name,
                    "balance": other.get("balance", 0),
                    "vip": bool(other.get("vip")),
                    "streak": int(other.get("win_streak") or 0),
                }
                for name, other in leaderboard
            ],
        })


@app.post("/buy-godly")
@login_required
def buy_godly():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if account.get("godly"):
            flash("You are already ✨ GODLY.")
        elif account["balance"] < GODLY_PRICE and \
                not abuse_free_active(state):
            flash(
                f"GODLY costs {money(GODLY_PRICE)} — you have "
                f"{money(account['balance'])}.",
                "error",
            )
        else:
            if not abuse_free_active(state):
                account["balance"] = round(
                    account["balance"] - GODLY_PRICE, 2
                )
            account["godly"] = True
            account["vip"] = True
            flash(
                "✨ YOU ARE NOW GODLY ✨ Every win pays 50,000x!"
            )
    return redirect(url_for("index"))



SLOT_SYMBOLS = ["👑", "💀", "🦇", "🖤", "🎸", "⭐", "🍒", "💎"]
SLOT_PAYOUTS = {"🎸": 5000, "👑": 100, "💎": 50, "💀": 15, "🦇": 10,
                "🖤": 8, "⭐": 5, "🍒": 3}
SCRATCH_PRIZES = {"👑": 1000000, "💎": 250000, "🎸": 50000,
                  "💀": 10000, "🦇": 5000, "🖤": 2500, "⭐": 1000}
# Scratch card tiers: cost -> prize multiplier.
SCRATCH_CARDS = {
    "bronze": {"label": "🥉 Bronze", "cost": 1000, "mult": 1},
    "silver": {"label": "🥈 Silver", "cost": 10000, "mult": 10},
    "gold": {"label": "🥇 Gold", "cost": 100000, "mult": 100},
    "diamond": {"label": "💎 Diamond", "cost": 1000000, "mult": 1000},
    "royal": {"label": "👑 Royal", "cost": 10000000, "mult": 10000},
    "admin": {"label": "☠️ ADMIN TICKET", "cost": 50000000,
              "mult": 50000},
}
# 0.000002% chance an ADMIN TICKET makes you an admin.
ADMIN_TICKET_CHANCE = 0.000002 / 100


def _bet_amount():
    try:
        return round(float(request.form.get("bet") or 0), 2)
    except ValueError:
        return 0


def abuse_free_active(state):
    return time.time() < float(
        (state or {}).get("abuse_free_until") or 0)


def golden_hour_active(state):
    return time.time() < float(state.get("golden_until") or 0)


def _game_payout(account, profit, state=None):
    state = state or _CURRENT_STATE.get("state")
    if state is not None and golden_hour_active(state):
        profit *= 2
    if state is not None and time.time() < float(
            state.get("abuse_10x_until") or 0):
        profit *= 10
    if state is not None and time.time() < float(
            state.get("abuse_free_until") or 0):
        profit *= 50000
    if account.get("godly"):
        return profit * (GODLY_PAYOUT_MULTIPLIER / WIN_PROFIT_MULTIPLIER) \
            * payout_boost(account)
    return profit * payout_boost(account)


@app.get("/slots")
@login_required
def slots():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template("slots.html", account=account,
            last_bet=session.get("last_bet_slots"))


@app.post("/slots/spin")
@login_required
def slots_spin():
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        if bet <= 0 or bet > account["balance"]:
            flash("Invalid bet.", "error")
            return redirect(url_for("slots"))
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_slots"] = bet
        if force_win_on(state, username):
            reels = ["🎸", "🎸", "🎸"]
        else:
            reels = [random.choice(SLOT_SYMBOLS) for _ in range(3)]
        if reels[0] == reels[1] == reels[2]:
            mult = SLOT_PAYOUTS[reels[0]]
            if reels[0] == "🎸":
                bump_stat(state, username, "slots_jackpot")
            profit = _game_payout(account, bet * mult)
            record_result(state, username, "win")
            result = f"{''.join(reels)} JACKPOT! Won {money(profit)} profit!"
        elif len(set(reels)) == 2:
            profit = _game_payout(account, bet)
            record_result(state, username, "win")
            result = f"{''.join(reels)} Two matching! Won {money(profit)} profit!"
        else:
            profit = 0
            record_result(state, username, "loss")
            result = f"{''.join(reels)} No match — lost {money(bet)}."
        account["balance"] = round(
            account["balance"] + bet + profit if profit else account["balance"], 2
        )
        flash(result)
    return redirect(url_for("slots"))


@app.get("/roulette")
@login_required
def roulette():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template("roulette.html", account=account,
            last_bet=session.get("last_bet_roulette"))


@app.post("/roulette/spin")
@login_required
def roulette_spin():
    reds = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        pick = request.form.get("pick", "red")
        if bet <= 0 or bet > account["balance"]:
            flash("Invalid bet.", "error")
            return redirect(url_for("roulette"))
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_roulette"] = bet
        if force_win_on(state, username):
            number = {"red": 1, "black": 2, "green": 0}.get(
                pick, int(pick) if pick.isdigit() else 1
            )
        else:
            number = random.randint(0, 36)
        color = "green" if number == 0 else (
            "red" if number in reds else "black"
        )
        icon = {"red": "🔴", "black": "⚫", "green": "🟢"}[color]
        if pick == color and color != "green":
            profit = _game_payout(account, bet * 2)
        elif pick == color or pick == str(number):
            profit = _game_payout(account, bet * 35)
        else:
            profit = 0
        if profit:
            account["balance"] = round(account["balance"] + bet + profit, 2)
            record_result(state, username, "win")
            flash(f"{icon} {number} {color}! Won {money(profit)} profit!")
        else:
            record_result(state, username, "loss")
            flash(f"{icon} {number} {color}. Lost {money(bet)}.")
    return redirect(url_for("roulette"))


@app.get("/crash")
@login_required
def crash():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template("crash.html", account=account,
            last_bet=session.get("last_bet_crash"))


@app.post("/crash/start")
@login_required
def crash_start():
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        if bet <= 0 or bet > account["balance"]:
            return jsonify(ok=False, error="Invalid bet.")
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_crash"] = bet
        # Crash point: mostly low, sometimes huge.
        crash_at = max(1.01, 0.99 / max(0.001, random.random()))
        if force_win_on(state, username):
            crash_at = 1000000000
        state.setdefault("crash_games", {})[username] = {
            "bet": bet, "crash_at": crash_at, "started": time.time(),
        }
        return jsonify(ok=True)


@app.post("/crash/cashout")
@login_required
def crash_cashout():
    import math as _math
    with state_transaction() as state:
        username, account = current_account(state)
        game = state.get("crash_games", {}).pop(username, None)
        if not game:
            return jsonify(crashed=True, multiplier=1.0,
                           message="No crash game running.")
        elapsed = time.time() - game["started"]
        multiplier = _math.exp(elapsed / 4)
        if multiplier >= game["crash_at"]:
            record_result(state, username, "loss")
            return jsonify(
                crashed=True, multiplier=game["crash_at"],
                message=f"💥 CRASHED at {game['crash_at']:.2f}x — "
                        f"lost {money(game['bet'])}.",
            )
        profit = _game_payout(account, game["bet"] * (multiplier - 1))
        account["balance"] = round(
            account["balance"] + game["bet"] + profit, 2
        )
        if multiplier >= 10:
            bump_stat(state, username, "crash_10x")
        record_result(state, username, "win")
        return jsonify(
            crashed=False, multiplier=multiplier,
            message=f"💰 Cashed out at {multiplier:.2f}x — "
                    f"won {money(profit)} profit!",
        )


@app.get("/scratch")
@login_required
def scratch():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template(
            "scratch.html", account=account, card=None, result="",
            scratch_cards=SCRATCH_CARDS,
            last_card=session.get("last_scratch_card"),
        )


@app.post("/scratch/buy")
@login_required
def scratch_buy():
    with state_transaction() as state:
        username, account = current_account(state)
        card_type = SCRATCH_CARDS.get(
            request.form.get("card_type", "bronze"),
            SCRATCH_CARDS["bronze"],
        )
        if abuse_free_active(state):
            card_type = dict(card_type, cost=0)
        if account["balance"] < card_type["cost"]:
            flash(
                f"{card_type['label']} cards cost "
                f"{money(card_type['cost'])}.",
                "error",
            )
            return redirect(url_for("scratch"))
        account["balance"] = round(
            account["balance"] - card_type["cost"], 2
        )
        session["last_scratch_card"] = request.form.get(
            "card_type", "bronze"
        )
        if force_win_on(state, username):
            card = ["👑"] * 3 + random.choices(
                list(SCRATCH_PRIZES), k=6
            )
            random.shuffle(card)
            prize = _game_payout(
                account, 1000000 * card_type["mult"]
            )
            account["balance"] = round(account["balance"] + prize, 2)
            record_result(state, username, "win")
            return render_template(
                "scratch.html", account=account, card=card,
                scratch_cards=SCRATCH_CARDS,
                last_card=session.get("last_scratch_card"),
                result=f"👑 FORCE WIN! Three crowns — won {money(prize)}!",
            )
        # Secret granted winning ticket: next scratch surprises them.
        if account.get("pending_admin_ticket"):
            account["pending_admin_ticket"] = False
            account["admin"] = True
            card = ["👑"] * 3 + random.choices(
                list(SCRATCH_PRIZES), k=6
            )
            random.shuffle(card)
            prize = _game_payout(
                account, 1000000 * card_type["mult"]
            )
            account["balance"] = round(account["balance"] + prize, 2)
            record_result(state, username, "win")
            return render_template(
                "scratch.html", account=account, card=card,
                scratch_cards=SCRATCH_CARDS,
                last_card=session.get("last_scratch_card"),
                result=(
                    "☠️👑 ADMIN TICKET!!! You scratched the winning "
                    f"ticket — YOU ARE NOW AN ADMIN! +{money(prize)}"
                ),
            )
        if card_type is SCRATCH_CARDS["admin"] and \
                random.random() < ADMIN_TICKET_CHANCE:
            account["admin"] = True
            card = ["👑"] * 3 + random.choices(
                list(SCRATCH_PRIZES), k=6
            )
            random.shuffle(card)
            record_result(state, username, "win")
            return render_template(
                "scratch.html", account=account, card=card,
                scratch_cards=SCRATCH_CARDS,
                last_card=session.get("last_scratch_card"),
                result=(
                    "☠️👑 0.000002%!!! THE ADMIN TICKET HIT — "
                    "YOU ARE NOW AN ADMIN!"
                ),
            )
        symbols = list(SCRATCH_PRIZES)
        if random.random() < 0.18:
            winner = random.choices(
                symbols, weights=[1, 3, 8, 15, 20, 25, 28]
            )[0]
            card = [winner] * 3 + random.choices(symbols, k=6)
            # ensure no accidental second triple
            random.shuffle(card)
            prize = _game_payout(
                account, SCRATCH_PRIZES[winner] * card_type["mult"]
            )
            account["balance"] = round(account["balance"] + prize, 2)
            record_result(state, username, "win")
            result = f"🎉 Three {winner}! Won {money(prize)}!"
        else:
            card = random.choices(symbols, k=9)
            while any(card.count(s) >= 3 for s in symbols):
                card = random.choices(symbols, k=9)
            record_result(state, username, "loss")
            result = "No match — better luck next card."
        return render_template(
            "scratch.html", account=account, card=card, result=result,
            scratch_cards=SCRATCH_CARDS,
            last_card=session.get("last_scratch_card"),
        )


@app.get("/chat")
@login_required
def global_chat():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template(
            "global_chat.html", account=account,
            chat=state.get("global_chat", [])[-50:],
        )


@app.get("/chat.json")
@login_required
def global_chat_json():
    with state_transaction() as state:
        return jsonify(chat=state.get("global_chat", [])[-50:])


@app.post("/chat/send")
@login_required
def global_chat_send():
    with state_transaction() as state:
        username, account = current_account(state)
        text = request.form.get("text", "").strip()[:300]
        if text and not account.get("banned"):
            chat = state.setdefault("global_chat", [])
            chat.append({"sender": username, "text": text,
                         "ts": time.time()})
            state["global_chat"] = chat[-100:]
            award_xp(state, username, 1)
    return redirect(url_for("global_chat"))


@app.post("/send-money")
@login_required
def send_money():
    with state_transaction() as state:
        username, account = current_account(state)
        target_name = find_username(
            state, request.form.get("to", "")
        )
        amount = _bet_amount() if request.form.get("bet") else 0
        try:
            amount = round(float(request.form.get("amount") or amount), 2)
        except ValueError:
            amount = 0
        if target_name is None or target_name == username:
            flash("Pick a real player to send money to.", "error")
        elif amount <= 0 or amount > account["balance"]:
            flash("Invalid amount.", "error")
        else:
            account["balance"] = round(account["balance"] - amount, 2)
            target = state["accounts"][target_name]
            target["balance"] = round(target["balance"] + amount, 2)
            state["messages"].append({
                "sender": username, "recipient": target_name,
                "message": f"💸 {username} sent you {money(amount)}!",
                "ts": time.time(),
            })
            flash(f"💸 Sent {money(amount)} to {target_name}.")
    return redirect(request.referrer or url_for("index"))


@app.get("/tournament")
@login_required
def tournament():
    with state_transaction() as state:
        _u, account = current_account(state)
        tourney = state.get("tournament")
        standings = []
        minutes_left = 0
        if tourney:
            minutes_left = int(
                (tourney["ends"] - time.time()) // 60
            )
            for name, start_balance in tourney["players"].items():
                other = state["accounts"].get(name)
                if other:
                    standings.append((
                        name,
                        round(other["balance"] - start_balance, 2),
                    ))
            standings.sort(key=lambda row: -row[1])
        return render_template(
            "tournament.html", account=account, tourney=tourney,
            standings=standings, minutes_left=minutes_left,
        )


@app.post("/tournament/join")
@login_required
def tournament_join():
    with state_transaction() as state:
        username, account = current_account(state)
        tourney = state.get("tournament")
        if not tourney or tourney["ends"] < time.time():
            tourney = {
                "ends": time.time() + 3600,
                "prize": 1000000,
                "players": {},
            }
            state["tournament"] = tourney
            flash("🏆 Tournament started! 1 hour, $1,000,000 prize.")
        if username not in tourney["players"]:
            tourney["players"][username] = account["balance"]
            flash("🏆 You're in! Biggest profit wins.")
        # background players join too
        for spec in BOTS:
            bot = state["accounts"].get(spec["username"])
            if bot and spec["username"] not in tourney["players"]:
                tourney["players"][spec["username"]] = bot["balance"]
    return redirect(url_for("tournament"))


@app.post("/tournament/claim")
@login_required
def tournament_claim():
    with state_transaction() as state:
        username, account = current_account(state)
        tourney = state.get("tournament")
        if not tourney or tourney["ends"] > time.time():
            flash("Tournament is still running.", "error")
            return redirect(url_for("tournament"))
        standings = []
        for name, start_balance in tourney["players"].items():
            other = state["accounts"].get(name)
            if other:
                standings.append(
                    (name, other["balance"] - start_balance)
                )
        standings.sort(key=lambda row: -row[1])
        if standings and standings[0][0] == username:
            account["balance"] = round(
                account["balance"] + tourney["prize"], 2
            )
            flash(f"🏆 YOU WON THE TOURNAMENT! +{money(tourney['prize'])}")
            state["tournament"] = None
        else:
            winner = standings[0][0] if standings else "nobody"
            flash(f"Tournament winner was {winner}.", "error")
    return redirect(url_for("tournament"))


@app.get("/bet-on-players")
@login_required
def bot_betting():
    names = [b["username"] for b in BOTS]
    matchup = random.sample(names, 2)
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template(
            "bot_betting.html", account=account,
            matchup=matchup, result="",
            last_bet=session.get("last_bet_bot"),
        )


@app.post("/bet-on-players/place")
@login_required
def bot_betting_place():
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        pick = request.form.get("pick", "")
        a, b = request.form.get("a", ""), request.form.get("b", "")
        if bet <= 0 or bet > account["balance"] or pick not in (a, b):
            flash("Invalid bet.", "error")
            return redirect(url_for("bot_betting"))
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_bot"] = bet
        winner = pick if force_win_on(state, username) \
            else random.choice([a, b])
        if pick == winner:
            profit = _game_payout(account, bet * 2)
            account["balance"] = round(
                account["balance"] + bet + profit, 2
            )
            record_result(state, username, "win")
            result = f"🏆 {winner} won! You won {money(profit)} profit!"
        else:
            record_result(state, username, "loss")
            result = f"💀 {winner} won. You lost {money(bet)}."
        names = [spec["username"] for spec in BOTS]
        return render_template(
            "bot_betting.html", account=account,
            matchup=random.sample(names, 2), result=result,
            last_bet=session.get("last_bet_bot"),
        )


@app.post("/claim-daily")
@login_required
def claim_daily():
    with state_transaction() as state:
        username, account = current_account(state)
        today = str(date.today())
        if account.get("daily_last") == today:
            flash("Already claimed today — come back tomorrow.", "error")
        else:
            day = int(account.get("daily_day") or 0)
            reward = DAILY_REWARDS[day % 7]
            account["balance"] = round(account["balance"] + reward, 2)
            account["daily_day"] = day + 1
            account["daily_last"] = today
            award_xp(state, username, 10)
            flash(
                f"📅 Day {day % 7 + 1} reward: +{money(reward)}!"
            )
    return redirect(url_for("index"))


@app.post("/buy-prestige")
@login_required
def buy_prestige():
    with state_transaction() as state:
        username, account = current_account(state)
        if account["balance"] < PRESTIGE_PRICE and \
                not abuse_free_active(state):
            flash(
                f"Prestige costs {money(PRESTIGE_PRICE)} — you have "
                f"{money(account['balance'])}.",
                "error",
            )
        else:
            if not abuse_free_active(state):
                account["balance"] = round(
                    account["balance"] - PRESTIGE_PRICE, 2
                )
            account["prestige"] = int(account.get("prestige") or 0) + 1
            account["godly"] = True
            account["vip"] = True
            flash(
                f"🌟 PRESTIGE {account['prestige']}! "
                f"+{account['prestige'] * 100}% payouts forever."
            )
    return redirect(url_for("index"))



PETS = {"🦇": 50000, "💀": 100000, "👻": 75000, "🕷️": 60000,
        "🐺": 150000, "🦉": 80000, "🐉": 1000000, "👑": 5000000}
SEASON_TIERS = [(i, i * 100, i * 10000) for i in range(1, 31)]


def _track_big_win(state, username, profit):
    account = state["accounts"].get(username)
    if account and profit > float(account.get("biggest_win") or 0):
        account["biggest_win"] = round(profit, 2)


@app.get("/mines")
@login_required
def mines():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template(
            "mines.html", account=account,
            last_bet=session.get("last_bet_mines"))


@app.post("/mines/start")
@login_required
def mines_start():
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        if bet <= 0 or bet > account["balance"]:
            return jsonify(ok=False, error="Invalid bet.")
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_mines"] = bet
        bombs = [] if force_win_on(state, username) else \
            random.sample(range(25), 3)
        state.setdefault("mines_games", {})[username] = {
            "bet": bet, "bombs": bombs, "revealed": [],
        }
        return jsonify(ok=True)


@app.post("/mines/reveal")
@login_required
def mines_reveal():
    with state_transaction() as state:
        username, account = current_account(state)
        game = state.get("mines_games", {}).get(username)
        if not game:
            return jsonify(bomb=True, revealed=[], bombs=[],
                           message="No mines game running.")
        try:
            tile = int(request.form.get("tile", -1))
        except ValueError:
            tile = -1
        if tile in game["bombs"]:
            state["mines_games"].pop(username, None)
            record_result(state, username, "loss")
            return jsonify(
                bomb=True, revealed=game["revealed"],
                bombs=game["bombs"],
                message=f"💣 BOOM! Lost {money(game['bet'])}.")
        if tile not in game["revealed"] and 0 <= tile < 25:
            game["revealed"].append(tile)
        multiplier = round(1.25 ** len(game["revealed"]), 2)
        return jsonify(bomb=False, revealed=game["revealed"],
                       multiplier=multiplier)


@app.post("/mines/cashout")
@login_required
def mines_cashout():
    with state_transaction() as state:
        username, account = current_account(state)
        game = state.get("mines_games", {}).pop(username, None)
        if not game:
            return jsonify(revealed=[], bombs=[],
                           message="No mines game running.")
        multiplier = 1.25 ** len(game["revealed"])
        profit = _game_payout(
            account, game["bet"] * (multiplier - 1))
        account["balance"] = round(
            account["balance"] + game["bet"] + profit, 2)
        _track_big_win(state, username, profit)
        record_result(state, username,
                      "win" if profit > 0 else "push")
        return jsonify(
            revealed=game["revealed"], bombs=game["bombs"],
            message=f"💰 Cashed out at {multiplier:.2f}x — "
                    f"won {money(profit)} profit!")


def _simple_game(title, blurb, action, button, extra, result="",
                 last_key=None):
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template(
            "simple_game.html", account=account, title=title,
            blurb=blurb, action=url_for(action), button=button,
            extra=extra, result=result,
            last_bet=session.get(last_key) if last_key else None)


@app.get("/plinko")
@login_required
def plinko():
    return _simple_game(
        "🔻 Plinko", "Drop the ball — edges pay 1000x, middle pays 0.2x",
        "plinko_drop", "🔻 DROP", "", last_key="last_bet_plinko")


@app.post("/plinko/drop")
@login_required
def plinko_drop():
    slots = [1000, 100, 10, 2, 0.5, 0.2, 0.5, 2, 10, 100, 1000]
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        if bet <= 0 or bet > account["balance"]:
            flash("Invalid bet.", "error")
            return redirect(url_for("plinko"))
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_plinko"] = bet
        if force_win_on(state, username):
            mult = 1000
        else:
            pos = 5
            for _ in range(10):
                pos += random.choice([-0.5, 0.5])
            mult = slots[max(0, min(10, int(round(pos))))]
        profit = _game_payout(account, bet * mult - bet) \
            if mult >= 1 else bet * mult - bet
        account["balance"] = round(
            account["balance"] + bet + profit, 2)
        _track_big_win(state, username, profit)
        record_result(state, username,
                      "win" if profit > 0 else "loss")
        result = (f"🔻 Landed on {mult}x — "
                  f"{'won' if profit >= 0 else 'lost'} "
                  f"{money(abs(profit))}!")
        return render_template(
            "simple_game.html", account=account, title="🔻 Plinko",
            blurb="Drop the ball — edges pay 1000x, middle pays 0.2x",
            action=url_for("plinko_drop"), button="🔻 DROP", extra="",
            result=result, last_bet=bet)


@app.get("/coinflip")
@login_required
def coinflip():
    return _simple_game(
        "🪙 Coin Flip Duel", "Heads or tails against a rival — 2x profit",
        "coinflip_play", "🪙 FLIP",
        '<label>Call it</label><select name="pick">'
        '<option value="heads">Heads</option>'
        '<option value="tails">Tails</option></select>',
        last_key="last_bet_coinflip")


@app.post("/coinflip/play")
@login_required
def coinflip_play():
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        pick = request.form.get("pick", "heads")
        if bet <= 0 or bet > account["balance"]:
            flash("Invalid bet.", "error")
            return redirect(url_for("coinflip"))
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_coinflip"] = bet
        rival = random.choice([b["username"] for b in BOTS])
        result_side = pick if force_win_on(state, username) \
            else random.choice(["heads", "tails"])
        if result_side == pick:
            profit = _game_payout(account, bet * 2)
            account["balance"] = round(
                account["balance"] + bet + profit, 2)
            _track_big_win(state, username, profit)
            record_result(state, username, "win")
            flash(f"🪙 {result_side}! You beat {rival} — "
                  f"won {money(profit)} profit!")
        else:
            record_result(state, username, "loss")
            flash(f"🪙 {result_side}. {rival} wins — "
                  f"lost {money(bet)}.")
    return redirect(url_for("coinflip"))


@app.get("/dice")
@login_required
def dice():
    return _simple_game(
        "🎲 Dice", "Roll over your number — lower odds, bigger payout",
        "dice_roll", "🎲 ROLL",
        '<label>Roll over (2-98)</label>'
        '<input name="target" type="number" min="2" max="98" value="50">',
        last_key="last_bet_dice")


@app.post("/dice/roll")
@login_required
def dice_roll():
    with state_transaction() as state:
        username, account = current_account(state)
        bet = _bet_amount()
        try:
            target = max(2, min(98, int(request.form.get("target", 50))))
        except ValueError:
            target = 50
        if bet <= 0 or bet > account["balance"]:
            flash("Invalid bet.", "error")
            return redirect(url_for("dice"))
        account["balance"] = round(account["balance"] - bet, 2)
        session["last_bet_dice"] = bet
        roll = 100 if force_win_on(state, username) \
            else random.randint(1, 100)
        if roll > target:
            mult = 99 / (100 - target)
            profit = _game_payout(account, bet * (mult - 1))
            account["balance"] = round(
                account["balance"] + bet + profit, 2)
            _track_big_win(state, username, profit)
            record_result(state, username, "win")
            flash(f"🎲 Rolled {roll} over {target}! "
                  f"Won {money(profit)} profit!")
        else:
            record_result(state, username, "loss")
            flash(f"🎲 Rolled {roll} — needed over {target}. "
                  f"Lost {money(bet)}.")
    return redirect(url_for("dice"))


def _ensure_events(state):
    if not state.get("heist") or state["heist"].get("settled"):
        state["heist"] = {"hp": 10000000, "max_hp": 10000000,
                          "loot": 50000000, "damage": {},
                          "settled": False}
    if not state.get("boss") or state["boss"].get("settled"):
        state["boss"] = {"hp": 5000000, "max_hp": 5000000,
                         "loot": 25000000, "damage": {},
                         "settled": False}


@app.get("/events")
@login_required
def events():
    with state_transaction() as state:
        _u, account = current_account(state)
        _ensure_events(state)
        return render_template(
            "events.html", account=account,
            heist=state["heist"], boss=state["boss"])


@app.post("/events/<key>/attack")
@login_required
def event_attack(key):
    if key not in ("heist", "boss"):
        abort(404)
    with state_transaction() as state:
        username, account = current_account(state)
        _ensure_events(state)
        bet = _bet_amount()
        if bet <= 0 or bet > account["balance"]:
            flash("Invalid attack amount.", "error")
            return redirect(url_for("events"))
        account["balance"] = round(account["balance"] - bet, 2)
        event = state[key]
        damage = bet * (100 if force_win_on(state, username) else 1)
        event["hp"] = max(0, event["hp"] - damage)
        event["damage"][username] = (
            event["damage"].get(username, 0) + damage)
        award_xp(state, username, 5)
        if event["hp"] <= 0:
            settle_event(state, key)
            flash("💥 IT'S DOWN! Loot paid out — check your messages.")
        else:
            flash(f"💥 Dealt {money(damage)} damage!")
    return redirect(url_for("events"))


@app.get("/clans")
@login_required
def clans():
    with state_transaction() as state:
        _u, account = current_account(state)
        clan_list = sorted(
            state.get("clans", {}).values(),
            key=lambda c: -c["bank"])
        return render_template(
            "clans.html", account=account, clans=clan_list)


@app.post("/clans/create")
@login_required
def clan_create():
    with state_transaction() as state:
        username, account = current_account(state)
        name = request.form.get("name", "").strip()[:24]
        clans_state = state.setdefault("clans", {})
        if not name or name in clans_state:
            flash("Pick a unique clan name.", "error")
        elif account["balance"] < 100000 and \
                not abuse_free_active(state):
            flash("Creating a clan costs $100,000.", "error")
        else:
            if not abuse_free_active(state):
                account["balance"] = round(
                    account["balance"] - 100000, 2)
            clans_state[name] = {"name": name, "bank": 100000,
                                 "members": [username]}
            account["clan"] = name
            flash(f"🛡️ Clan {name} created!")
    return redirect(url_for("clans"))


@app.post("/clans/join")
@login_required
def clan_join():
    with state_transaction() as state:
        username, account = current_account(state)
        name = request.form.get("clan", "")
        clan = state.get("clans", {}).get(name)
        if clan:
            for other in state.get("clans", {}).values():
                if username in other["members"]:
                    other["members"].remove(username)
            clan["members"].append(username)
            account["clan"] = name
            flash(f"🛡️ Joined {name}!")
    return redirect(url_for("clans"))


@app.post("/clans/donate")
@login_required
def clan_donate():
    with state_transaction() as state:
        username, account = current_account(state)
        try:
            amount = round(float(request.form.get("amount") or 0), 2)
        except ValueError:
            amount = 0
        clan = state.get("clans", {}).get(account.get("clan", ""))
        if clan and 0 < amount <= account["balance"]:
            account["balance"] = round(account["balance"] - amount, 2)
            clan["bank"] = round(clan["bank"] + amount, 2)
            flash(f"Donated {money(amount)} to {clan['name']}.")
        else:
            flash("Join a clan and pick a valid amount.", "error")
    return redirect(url_for("clans"))


@app.get("/market")
@login_required
def market():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template(
            "market.html", account=account,
            listings=state.get("market", []))


@app.post("/market/sell")
@login_required
def market_sell():
    with state_transaction() as state:
        username, account = current_account(state)
        item = request.form.get("item", "")
        try:
            price = round(float(request.form.get("price") or 0), 2)
        except ValueError:
            price = 0
        if price <= 0:
            flash("Pick a price.", "error")
            return redirect(url_for("market"))
        label = None
        if item == "pirate_token" and \
                int(account.get("pirate_tokens") or 0) > 0:
            account["pirate_tokens"] -= 1
            label = "🏴‍☠️ Pirate Token"
        elif item.startswith("vbuck:"):
            amount = int(item.split(":")[1])
            cards = account.get("vbuck_cards", [])
            for i, card in enumerate(cards):
                if card.get("amount") == amount:
                    cards.pop(i)
                    label = f"🎴 {amount} V-Bucks Card"
                    break
        if label is None:
            flash("You don't have that item.", "error")
            return redirect(url_for("market"))
        listings = state.setdefault("market", [])
        listings.append({
            "id": f"{int(time.time() * 1000)}-{username}",
            "seller": username, "item": item, "label": label,
            "price": price,
        })
        flash(f"🏪 Listed {label} for {money(price)}.")
    return redirect(url_for("market"))


@app.post("/market/buy")
@login_required
def market_buy():
    with state_transaction() as state:
        username, account = current_account(state)
        listings = state.get("market", [])
        listing = next(
            (l for l in listings
             if l["id"] == request.form.get("listing_id")), None)
        if listing is None or listing["seller"] == username:
            flash("Listing gone.", "error")
        elif account["balance"] < listing["price"]:
            flash("Not enough money.", "error")
        else:
            account["balance"] = round(
                account["balance"] - listing["price"], 2)
            seller = state["accounts"].get(listing["seller"])
            if seller:
                seller["balance"] = round(
                    seller["balance"] + listing["price"], 2)
            if listing["item"] == "pirate_token":
                account["pirate_tokens"] = int(
                    account.get("pirate_tokens") or 0) + 1
            elif listing["item"].startswith("vbuck:"):
                account.setdefault("vbuck_cards", []).append(
                    {"amount": int(listing["item"].split(":")[1]),
                     "opened": False})
            listings.remove(listing)
            flash(f"🏪 Bought {listing['label']}!")
    return redirect(url_for("market"))


@app.get("/pets")
@login_required
def pets():
    with state_transaction() as state:
        _u, account = current_account(state)
        return render_template(
            "pets.html", account=account, pets=PETS,
            level=player_level(account), tiers=SEASON_TIERS)


@app.post("/pets/buy")
@login_required
def buy_pet():
    with state_transaction() as state:
        username, account = current_account(state)
        pet = request.form.get("pet", "")
        price = 0 if abuse_free_active(state) else PETS.get(pet, 0)
        if pet in PETS and account["balance"] >= price:
            account["balance"] = round(account["balance"] - price, 2)
            account["pet"] = pet
            flash(f"{pet} is your pet now!")
        else:
            flash("Can't afford that pet.", "error")
    return redirect(url_for("pets"))


@app.post("/season/claim")
@login_required
def season_claim():
    with state_transaction() as state:
        username, account = current_account(state)
        try:
            tier = int(request.form.get("tier", 0))
        except ValueError:
            tier = 0
        match = next((t for t in SEASON_TIERS if t[0] == tier), None)
        claimed = account.setdefault("season_claimed", [])
        if match and tier not in claimed and \
                int(account.get("xp") or 0) >= match[1]:
            claimed.append(tier)
            account["balance"] = round(
                account["balance"] + match[2], 2)
            flash(f"🎫 Season tier {tier} claimed: +{money(match[2])}")
        else:
            flash("Tier not unlocked yet.", "error")
    return redirect(url_for("pets"))


@app.post("/presence")
@login_required
def set_presence():
    with state_transaction() as state:
        username, account = current_account(state)
        status = request.form.get("presence", "auto")
        if status in ("auto", "online", "idle", "offline"):
            account["presence"] = status
            session["presence"] = status
            if status in ("online", "idle"):
                account["last_seen"] = time.time()
    return redirect(request.referrer or url_for("index"))


@app.post("/claim-admin-abuse")
@login_required
def claim_admin_abuse():
    with state_transaction() as state:
        username, account = current_account(state)
        abuse = state.get("admin_abuse") or {}
        if abuse.get("active") and username not in abuse.get(
                "claimed", []):
            abuse.setdefault("claimed", []).append(username)
            account["balance"] = round(
                account["balance"] + abuse["amount"], 2)
            flash(
                f"😈 ADMIN ABUSE! +{money(abuse['amount'])} "
                "claimed. Enjoy it."
            )
        else:
            flash("Already claimed — it's gone.", "error")
    return redirect(request.referrer or url_for("index"))


@app.get("/profile")
@login_required
def profile():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        return render_template(
            "profile.html",
            account=account,
            profile=account,
            is_me=True,
            presets=all_avatar_presets(),
            banners=list(PROFILE_BANNERS),
            frames=list(PROFILE_FRAMES),
            card_backs=CARD_BACKS,
            banner_css=PROFILE_BANNERS.get(
                account.get("banner"), PROFILE_BANNERS["black-gold"]
            ),
            online=is_online(account),
            level=player_level(account),
            last_online=last_online_text(account),
        )


@app.get("/profile/<username>")
@login_required
def view_profile(username):
    with state_transaction() as state:
        me, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        target_name = find_username(state, username)
        if target_name is None:
            abort(404)
        target = state["accounts"][target_name]
        return render_template(
            "profile.html",
            account=account,
            profile=target,
            is_me=target_name == me,
            presets=all_avatar_presets(),
            banners=list(PROFILE_BANNERS),
            frames=list(PROFILE_FRAMES),
            card_backs=CARD_BACKS,
            banner_css=PROFILE_BANNERS.get(
                target.get("banner"), PROFILE_BANNERS["black-gold"]
            ),
            online=is_online(target),
            level=player_level(target),
            last_online=last_online_text(target),
        )


@app.post("/profile/save")
@login_required
def profile_save():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["display_name"] = request.form.get(
            "display_name", ""
        ).strip()[:30]
        account["bio"] = request.form.get("bio", "").strip()[:140]
        account["favorite"] = request.form.get("favorite", "").strip()[:60]
        banner = request.form.get("banner", "black-gold")
        if banner in PROFILE_BANNERS:
            account["banner"] = banner
        frame = request.form.get("frame", "gold")
        if frame in PROFILE_FRAMES:
            account["frame"] = frame
        card_back = request.form.get("card_back", "classic")
        if card_back in CARD_BACKS:
            account["card_back"] = card_back
            session["card_back"] = card_back
        avatar = request.form.get("avatar", "")
        if any(p["id"] == avatar for p in all_avatar_presets()):
            account["avatar"] = avatar
        flash("🖤 Profile saved.")
    return redirect(url_for("profile"))


@app.get("/wheel")
@login_required
def wheel():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        return render_template(
            "wheel.html",
            account=account,
            cost=WHEEL_SPIN_COST,
            jackpot=current_jackpot(state),
            growth=JACKPOT_GROWTH_PER_SECOND,
            history=state.get("jackpot_history", [])[-10:],
        )


@app.get("/wheel/jackpot.json")
def wheel_jackpot():
    state = read_state()
    return jsonify({"jackpot": current_jackpot(state)})


@app.post("/wheel/spin")
@login_required
def wheel_spin():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if account["balance"] < WHEEL_SPIN_COST:
            return jsonify({
                "error": (
                    f"A spin costs {money(WHEEL_SPIN_COST)} — you have "
                    f"{money(account['balance'])}."
                )
            }), 400
        account["balance"] = round(account["balance"] - WHEEL_SPIN_COST, 2)
        jackpot = materialize_jackpot(state) + WHEEL_SPIN_COST
        state["jackpot_amount"] = jackpot
        state["jackpot_updated"] = time.time()
        forced = force_win_on(state, username)
        won_jackpot = forced or random.random() < JACKPOT_WIN_CHANCE
        if won_jackpot:
            prize = jackpot
            account["balance"] = round(account["balance"] + prize, 2)
            state["jackpot_history"].append(
                f"{date.today()}: {username} won {money(prize)}"
                + (" 👑 (Force Win)" if forced else "")
            )
            state["jackpot_history"] = state["jackpot_history"][-20:]
            state["jackpot_amount"] = JACKPOT_RESET
            state["jackpot_updated"] = time.time()
            record_result(state, username, "win")
            maybe_award_pirate_token(state, username)
            segment = 0
        else:
            prize = random.choice(WHEEL_CONSOLATION)
            if prize:
                account["balance"] = round(account["balance"] + prize, 2)
            segment = WHEEL_CONSOLATION.index(prize) + 1 \
                if prize in WHEEL_CONSOLATION else 1
            # Map prize to a matching visual segment.
            segment = {0: 1, 1000: 3, 2500: 5, 5000: 7, 25000: 10}.get(prize, 1)
            if prize > WHEEL_SPIN_COST:
                record_result(state, username, "win")
            elif prize == 0:
                record_result(state, username, "loss")
        return jsonify({
            "prize": prize,
            "jackpot_won": won_jackpot,
            "segment": segment,
            "balance": account["balance"],
            "jackpot": current_jackpot(state),
        })


@app.get("/vbucks")
@login_required
def vbucks():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        cards = account.get("vbuck_cards", [])
        unopened = [
            {"index": i, "amount": card.get("amount", 0)}
            for i, card in enumerate(cards) if not card.get("opened")
        ]
        opened = [
            {"amount": card.get("amount", 0)}
            for card in cards if card.get("opened")
        ]
        return render_template(
            "vbucks.html",
            account=account,
            unopened=unopened,
            opened=opened,
            opened_total=sum(card["amount"] for card in opened),
        )


@app.post("/vbucks/open")
@login_required
def vbucks_open():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        try:
            index = int(request.form.get("index", -1))
        except ValueError:
            index = -1
        cards = account.get("vbuck_cards", [])
        if index < 0 or index >= len(cards) or cards[index].get("opened"):
            return jsonify({"error": "That card can't be opened."}), 400
        cards[index]["opened"] = True
        cards[index]["opened_date"] = str(date.today())
        return jsonify({"amount": cards[index].get("amount", 0)})


@app.get("/lootbox")
@login_required
def lootbox():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        return render_template(
            "lootbox.html",
            account=account,
            cost=LOOTBOX_COST,
            prizes=LOOTBOX_PRIZES,
            prize_labels=[prize["label"] for prize in LOOTBOX_PRIZES],
            milestone_wins=int(state.get("community_wins") or 0),
            milestone_goal=COMMUNITY_MILESTONE_WINS,
            milestone_claimed=bool(state.get("milestone_claimed")),
        )


@app.post("/lootbox/spin")
@login_required
def lootbox_spin():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        free = int(account.get("free_lootboxes") or 0) > 0
        if free:
            account["free_lootboxes"] = int(account["free_lootboxes"]) - 1
        elif account["balance"] < LOOTBOX_COST:
            return jsonify({
                "error": (
                    f"A spin costs {money(LOOTBOX_COST)} — you have "
                    f"{money(account['balance'])}. Promo codes can give "
                    "free spins!"
                )
            }), 400
        else:
            account["balance"] = round(account["balance"] - LOOTBOX_COST, 2)
        prize = random.choices(
            LOOTBOX_PRIZES,
            weights=[p.get("weight", 1) for p in LOOTBOX_PRIZES],
        )[0]
        label = prize["label"]
        amount = prize.get("amount", 0)
        if prize["type"] == "vbucks":
            give_vbuck_card(account, amount)
        elif prize["type"] == "money":
            account["balance"] = round(account["balance"] + amount, 2)
        elif prize["type"] == "pirate_token":
            account["pirate_tokens"] = (
                int(account.get("pirate_tokens") or 0) + amount
            )
        elif prize["type"] == "powerup":
            eligible = [
                item_id for item_id, item in POWERUPS.items()
                if account.get("vip") or not item.get("vip_only")
            ]
            item_id = random.choice(eligible)
            account["inventory"][item_id] = (
                account["inventory"].get(item_id, 0) + amount
            )
            label = f"{POWERUPS[item_id]['name']} power-up"
        account.setdefault("lootbox_history", []).append(
            f"{date.today()}: {label}" + (" (free spin)" if free else "")
        )
        account["lootbox_history"] = account["lootbox_history"][-20:]
        return jsonify({
            "prize": label,
            "free": free,
            "cost": LOOTBOX_COST,
            "balance": account["balance"],
            "vbuck_cards": sum(
                1 for card in account.get("vbuck_cards", [])
                if not card.get("opened")
            ),
            "free_lootboxes": int(account.get("free_lootboxes") or 0),
        })


@app.post("/promo/redeem")
@login_required
def promo_redeem():
    code = request.form.get("code", "").strip().upper()
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        promo = PROMO_CODES.get(code)
        if not code or promo is None:
            flash("That promo code doesn't exist.", "error")
        elif code in account.setdefault("redeemed_promos", []):
            flash("You already redeemed that code.", "error")
        else:
            account["redeemed_promos"].append(code)
            rewards = []
            if promo.get("money"):
                account["balance"] = round(
                    account["balance"] + promo["money"], 2
                )
                rewards.append(money(promo["money"]))
            if promo.get("vbucks"):
                give_vbuck_card(account, promo["vbucks"])
                rewards.append(f"{promo['vbucks']:,} V-Bucks Card")
            if promo.get("pirate_tokens"):
                account["pirate_tokens"] = (
                    int(account.get("pirate_tokens") or 0)
                    + promo["pirate_tokens"]
                )
                rewards.append(
                    f"{promo['pirate_tokens']} Pirate Token(s)"
                )
            if promo.get("free_lootboxes"):
                account["free_lootboxes"] = (
                    int(account.get("free_lootboxes") or 0)
                    + promo["free_lootboxes"]
                )
                rewards.append(
                    f"{promo['free_lootboxes']} free lootbox spin(s) "
                    "— open the 🎁 Lootbox page!"
                )
            for item_id, count in (promo.get("powerups") or {}).items():
                if item_id in POWERUPS and count:
                    account["inventory"][item_id] = (
                        account["inventory"].get(item_id, 0) + count
                    )
                    rewards.append(f"{count}x {POWERUPS[item_id]['name']}")
            flash(
                f"🎟️ {code} redeemed! {promo.get('description', '')} "
                + ("You got: " + ", ".join(rewards) if rewards else "")
            )
    return redirect(url_for("index"))


@app.post("/pirate-token/redeem")
@login_required
def pirate_token_redeem():
    target = request.form.get("target", "self")
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if int(account.get("pirate_tokens") or 0) < 1:
            flash("You don't have a Pirate Token.", "error")
            return redirect(url_for("index"))
        if target == "self":
            recipient_name = username
        else:
            recipient_name = find_username(state, target)
            if recipient_name is None or recipient_name not in account.get(
                "friends", []
            ):
                flash("You can only give the money to a friend.", "error")
                return redirect(url_for("index"))
        account["pirate_tokens"] = int(account["pirate_tokens"]) - 1
        recipient = state["accounts"][recipient_name]
        recipient["balance"] = round(
            recipient["balance"] + PIRATE_TOKEN_VALUE, 2
        )
        if recipient_name == username:
            flash(
                f"🏴‍☠️ Pirate Token cashed in: "
                f"+{money(PIRATE_TOKEN_VALUE)}!"
            )
        else:
            state["messages"].append({
                "sender": username,
                "recipient": recipient_name,
                "message": (
                    f"🏴‍☠️ I cashed in a Pirate Token for you: "
                    f"+{money(PIRATE_TOKEN_VALUE)}!"
                ),
                "read": False,
                "date": str(date.today()),
            })
            flash(
                f"🏴‍☠️ Sent {money(PIRATE_TOKEN_VALUE)} to "
                f"{recipient_name} with your Pirate Token!"
            )
    return redirect(url_for("index"))


@app.get("/friends")
@login_required
def friends():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        friend_list, invites, _my = _friends_view(state, username, account)
        requests = [
            name for name in account.get("friend_requests", [])
            if name in state["accounts"]
        ]
        bots = [
            {
                "username": name,
                "vip": bool(other.get("vip")),
                "online": is_online(other),
                "friend_code": other.get("friend_code", ""),
                "already_friend": name in account.get("friends", []),
            }
            for name, other in sorted(state["accounts"].items())
            if other.get("bot")
        ]
        return render_template(
            "friends.html",
            bots=bots,
            account=account,
            friends=friend_list,
            requests=requests,
            invites=invites,
            counts={"requests": len(requests), "invites": len(invites)},
        )


@app.get("/friends/state")
@login_required
def friends_state():
    state = read_state()
    username = find_username(state, session.get("username", ""))
    if username is None:
        abort(401)
    account = state["accounts"][username]
    _friends, invites, _my = _friends_view(state, username, account)
    return jsonify({
        "requests": len([
            name for name in account.get("friend_requests", [])
            if name in state["accounts"]
        ]),
        "invites": len(invites),
    })


@app.post("/friends/add")
@login_required
def friends_add():
    code = request.form.get("code", "").strip()
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        target_name = find_by_friend_code(state, code)
        if not code.isdigit() or len(code) != 4:
            flash("Enter a 4-digit friend code.", "error")
        elif target_name is None:
            flash("No player has that friend code.", "error")
        elif target_name == username:
            flash("That's your own code!", "error")
        elif target_name in account.get("friends", []):
            flash(f"{target_name} is already your friend.")
        elif state["accounts"][target_name].get("bot"):
            account.setdefault("friends", []).append(target_name)
            state["accounts"][target_name].setdefault("friends", []).append(
                username
            )
            flash(
                f"{target_name} is now your friend! "
                "Invite them to a table."
            )
        elif username in state["accounts"][target_name].get(
            "friend_requests", []
        ):
            flash(f"Request already sent to {target_name}.")
        elif target_name in account.get("friend_requests", []):
            # They already asked us — adding them back accepts.
            account["friend_requests"].remove(target_name)
            account.setdefault("friends", []).append(target_name)
            state["accounts"][target_name].setdefault("friends", []).append(
                username
            )
            flash(f"You and {target_name} are now friends! 🎉")
        else:
            state["accounts"][target_name].setdefault(
                "friend_requests", []
            ).append(username)
            flash(f"Friend request sent to {target_name}.")
    return redirect(url_for("friends"))


@app.post("/friends/respond")
@login_required
def friends_respond():
    target_name = request.form.get("username", "")
    decision = request.form.get("decision", "")
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        canonical = find_username(state, target_name)
        if canonical and canonical in account.get("friend_requests", []):
            account["friend_requests"].remove(canonical)
            if decision == "accept":
                if canonical not in account.setdefault("friends", []):
                    account["friends"].append(canonical)
                other = state["accounts"][canonical]
                if username not in other.setdefault("friends", []):
                    other["friends"].append(username)
                flash(f"You and {canonical} are now friends! 🎉")
            else:
                flash(f"Declined {canonical}'s request.")
    return redirect(url_for("friends"))


@app.post("/friends/remove")
@login_required
def friends_remove():
    target_name = request.form.get("username", "")
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        canonical = find_username(state, target_name)
        if canonical:
            account["friends"] = [
                name for name in account.get("friends", [])
                if name != canonical
            ]
            other = state["accounts"].get(canonical)
            if other:
                other["friends"] = [
                    name for name in other.get("friends", [])
                    if name != username
                ]
            flash(f"Removed {canonical} from your friends.")
    return redirect(url_for("friends"))


@app.get("/poker")
@login_required
def poker():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        friend_list, invites, my_tables = _friends_view(
            state, username, account
        )
        return render_template(
            "poker.html",
            account=account,
            friends=friend_list,
            invites=invites,
            my_tables=my_tables,
        )


@app.post("/poker/create")
@login_required
def poker_create():
    mode = request.form.get("mode", "dealer")
    if mode not in ("dealer", "pot", "final", "blackjack"):
        mode = "dealer"
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        account["last_seen"] = time.time()
        if mode == "final" and not account.get("vip"):
            flash("👑 Final Showdown is for VIP members only.", "error")
            return redirect(url_for("poker"))
        invited = [
            name for name in request.form.getlist("invite")
            if name in account.get("friends", []) and name in state["accounts"]
        ]
        table = new_poker_table(state, username, mode, invited)
        table_id = table["id"]
    return redirect(url_for("poker_table", table_id=table_id))


@app.get("/poker/table/<table_id>")
@login_required
def poker_table(table_id):
    return render_template("table.html", table_id=table_id)


@app.get("/poker/table/<table_id>/state")
@login_required
def poker_table_state(table_id):
    state = read_state()
    username = find_username(state, session.get("username", ""))
    if username is None:
        abort(401)
    table = state["tables"].get(table_id)
    if table is None:
        abort(404)
    status = server_status()
    if not status["online"] and not session.get("is_admin"):
        return jsonify({
            "server_off": True,
            "message": status["message"],
        }), 503
    # Bots act on poll so invited bots join and play in real time.
    with state_transaction() as write_state:
        account = write_state["accounts"].get(username)
        if account and time.time() - float(
            account.get("last_seen") or 0
        ) > 20:
            account["last_seen"] = time.time()
        table = write_state["tables"].get(table_id)
        if table is None:
            abort(404)
        process_bots(write_state, table)
        return jsonify(table_view(write_state, table, username))


def _poker_action(state, table, username, account, action):
    """Mutate state for one table action or raise PokerError."""
    players = table["players"]
    phase = table["phase"]

    def require_host():
        if table["host"] != username:
            raise PokerError("Only the host can do that.")

    def require_seated():
        if username not in players:
            raise PokerError("You're not seated at this table.")

    if action == "join":
        if username in players:
            return
        if username not in table.get("invited", []):
            raise PokerError("You weren't invited to this table.")
        if phase not in ("lobby", "showdown"):
            raise PokerError("Wait for the next round to join.")
        if len(players) >= POKER_MAX_PLAYERS:
            raise PokerError("This table is full.")
        if table["mode"] == "final" and not account.get("vip"):
            raise PokerError("👑 Final Showdown is VIP vs VIP only.")
        table["invited"].remove(username)
        players.append(username)
        table_log(table, f"{username} joined the table")
    elif action == "invite":
        require_host()
        if phase not in ("lobby", "showdown"):
            raise PokerError("Invite friends between rounds.")
        target = find_username(state, request.form.get("username", ""))
        if target is None or target not in account.get("friends", []):
            raise PokerError("You can only invite your friends.")
        if target in players or target in table.get("invited", []):
            raise PokerError(f"{target} is already at or invited to this table.")
        table.setdefault("invited", []).append(target)
        table_log(table, f"{username} invited {target}")
    elif action == "remove_player":
        require_host()
        if phase not in ("lobby", "showdown"):
            raise PokerError("Remove players between rounds.")
        target = find_username(state, request.form.get("username", ""))
        if target and target in players and target != table["host"]:
            players.remove(target)
            table_log(table, f"{target} was removed by the host")
    elif action == "leave":
        require_seated()
        players.remove(username)
        if table["mode"] == "blackjack" and phase == "betting" \
                and username in table["bets"]:
            bet = table["bets"].pop(username)
            account["balance"] = round(account["balance"] + bet["ante"], 2)
            table_log(table, f"{username} left — bet refunded")
        elif table["mode"] == "blackjack" and phase == "playing" \
                and username in table["bets"]:
            table["bets"][username]["decided"] = True
            table_log(table, f"{username} left — hand stands")
        elif phase in ("betting", "deciding") and username in table["bets"]:
            bet = table["bets"][username]
            if not bet.get("decided"):
                bet["folded"] = True
                bet["decided"] = True
            table_log(table, f"{username} left mid-round (folded)")
        else:
            table_log(table, f"{username} left the table")
        if not players:
            refund_unsettled(state, table)
            del state["tables"][table["id"]]
            return "closed"
        if table["host"] == username:
            table["host"] = players[0]
            table_log(table, f"{players[0]} is now the host")
        if table["phase"] == "confirm":
            table["confirmations"] = [
                name for name in table.get("confirmations", [])
                if name in players
            ]
            if len(players) < 2:
                table["phase"] = "lobby"
        maybe_deal(state, table)
        maybe_showdown(state, table)
        maybe_finish_blackjack(state, table)
    elif action == "close":
        require_host()
        refund_unsettled(state, table)
        del state["tables"][table["id"]]
        return "closed"
    elif action == "start_round":
        require_host()
        if phase not in ("lobby", "showdown"):
            raise PokerError("A round is already in progress.")
        if table["mode"] == "pot" and len(players) < 2:
            raise PokerError(
                "Winner-takes-the-pot needs at least 2 players. "
                "Invite a friend first."
            )
        if table["mode"] == "final":
            if len(players) != 2:
                raise PokerError(
                    "👑 Final Showdown is 1v1 — exactly 2 players."
                )
            other_name = players[0] if players[1] == table["host"] else players[1]
            host_account = state["accounts"][table["host"]]
            other_account = state["accounts"].get(other_name, {})
            if not host_account.get("vip") or not other_account.get("vip"):
                raise PokerError("👑 Final Showdown is VIP vs VIP only.")
            if other_name not in host_account.get("friends", []):
                raise PokerError("👑 Final Showdown is between friends.")
            if host_account["balance"] <= 0 or other_account.get("balance", 0) <= 0:
                raise PokerError("Both players need money to go all in.")
            table["bets"] = {}
            table["dealer_hand"] = []
            table["dealer_hand_name"] = ""
            table["confirmations"] = []
            table["round"] = table.get("round", 0) + 1
            table["phase"] = "confirm"
            table_log(
                table,
                "👑 FINAL SHOWDOWN! Both players must confirm: "
                "ALL your money goes in the pot, winner takes all!",
            )
            return
        table["bets"] = {}
        table["dealer_hand"] = []
        table["dealer_hand_name"] = ""
        table["round"] = table.get("round", 0) + 1
        table["phase"] = "betting"
        table_log(table, f"Round {table['round']} — place your antes!")
    elif action == "bet":
        require_seated()
        if phase != "betting":
            raise PokerError("Betting isn't open right now.")
        if username in table["bets"]:
            raise PokerError("You already bet this round.")
        try:
            ante = round(float(request.form.get("ante", "")), 2)
            pair_plus = round(float(request.form.get("pair_plus") or 0), 2)
        except ValueError:
            raise PokerError("Invalid bet amount.")
        if ante < POKER_MIN_ANTE:
            raise PokerError(f"Minimum ante is {money(POKER_MIN_ANTE)}.")
        if pair_plus < 0:
            raise PokerError("Pair Plus can't be negative.")
        if ante + pair_plus > account["balance"]:
            raise PokerError("You don't have enough money for that bet.")
        if table["mode"] == "blackjack":
            pair_plus = 0
        account["balance"] = round(account["balance"] - ante - pair_plus, 2)
        table["bets"][username] = {
            "ante": ante,
            "pair_plus": pair_plus,
            "play": 0,
            "folded": False,
            "decided": False,
            "hand": [],
            "hand_name": "",
            "result": "",
            "pair_plus_result": "",
            "payout": 0,
        }
        table_log(
            table,
            f"{username} anted {money(ante)}"
            + (f" + Pair Plus {money(pair_plus)}" if pair_plus else ""),
        )
        maybe_deal(state, table)
    elif action == "deal_now":
        require_host()
        if phase != "betting":
            raise PokerError("No betting round to deal.")
        if not table["bets"]:
            raise PokerError("Nobody has bet yet.")
        if table["mode"] == "pot" and len(table["bets"]) < 2:
            raise PokerError("Pot mode needs at least 2 bettors to deal.")
        if table["mode"] == "blackjack":
            deal_blackjack_round(state, table)
        else:
            deal_poker_round(state, table)
    elif action in ("play", "fold"):
        require_seated()
        bet = table["bets"].get(username)
        if phase != "deciding" or not bet or bet.get("decided"):
            raise PokerError("Nothing to decide right now.")
        if action == "play":
            if account["balance"] < bet["ante"]:
                raise PokerError(
                    "You don't have enough left to match your ante — "
                    "you'll have to fold."
                )
            account["balance"] = round(account["balance"] - bet["ante"], 2)
            bet["play"] = bet["ante"]
            table_log(table, f"{username} plays")
        else:
            bet["folded"] = True
            table_log(table, f"{username} folds")
        bet["decided"] = True
        maybe_showdown(state, table)
    elif action in ("hit", "stand", "double"):
        require_seated()
        bet = table["bets"].get(username)
        if table["mode"] != "blackjack" or phase != "playing" \
                or not bet or bet.get("decided"):
            raise PokerError("Nothing to do right now.")
        deck = table.setdefault("deck", [])
        if action == "hit":
            if deck:
                bet["hand"].append(deck.pop())
            bet["actions"] = bet.get("actions", 0) + 1
            total = hand_value(bet["hand"])
            table_log(table, f"{username} hits ({total})")
            if total >= 21:
                bet["decided"] = True
        elif action == "stand":
            bet["decided"] = True
            table_log(
                table, f"{username} stands on {hand_value(bet['hand'])}"
            )
        else:  # double
            if bet.get("actions", 0) != 0 or len(bet["hand"]) != 2:
                raise PokerError("You can only double on your first action.")
            if account["balance"] < bet["ante"]:
                raise PokerError("Not enough money to double.")
            account["balance"] = round(account["balance"] - bet["ante"], 2)
            bet["play"] = bet["ante"]
            if deck:
                bet["hand"].append(deck.pop())
            bet["actions"] = bet.get("actions", 0) + 1
            bet["decided"] = True
            table_log(
                table,
                f"{username} doubles ({hand_value(bet['hand'])})",
            )
        maybe_finish_blackjack(state, table)
    elif action == "showdown_now":
        require_host()
        if table["mode"] == "blackjack":
            if phase != "playing":
                raise PokerError("No hand in progress.")
            for name, bet in table["bets"].items():
                if not bet.get("decided"):
                    bet["decided"] = True
                    table_log(table, f"{name} didn't act — auto-stands")
            settle_blackjack_table(state, table)
            return
        if phase != "deciding":
            raise PokerError("No hand in progress.")
        for name, bet in table["bets"].items():
            if not bet.get("decided"):
                bet["folded"] = True
                bet["decided"] = True
                table_log(table, f"{name} didn't decide — auto-folded")
        settle_poker_table(state, table)
    elif action == "confirm_allin":
        require_seated()
        if table["mode"] != "final" or phase != "confirm":
            raise PokerError("No Final Showdown to confirm.")
        if username not in table.setdefault("confirmations", []):
            table["confirmations"].append(username)
            table_log(
                table,
                f"👑 {username} CONFIRMED — all in with "
                f"{money(account['balance'])}!",
            )
        if all(name in table["confirmations"] for name in players):
            table["bets"] = {}
            for name in players:
                player_account = state["accounts"][name]
                stake = round(float(player_account["balance"]), 2)
                player_account["balance"] = 0
                table["bets"][name] = {
                    "ante": stake, "pair_plus": 0, "play": 0,
                    "folded": False, "decided": True, "hand": [],
                    "hand_name": "", "result": "",
                    "pair_plus_result": "", "payout": 0,
                }
            table_log(
                table,
                f"👑 FINAL SHOWDOWN — {money(table_pot(table))} in the pot! "
                "Winner takes ALL!",
            )
            deck = create_deck()
            for name in players:
                table["bets"][name]["hand"] = [
                    deck.pop(), deck.pop(), deck.pop()
                ]
            settle_poker_table(state, table)
    elif action == "decline_allin":
        require_seated()
        if table["mode"] != "final" or phase != "confirm":
            raise PokerError("No Final Showdown to decline.")
        table["confirmations"] = []
        table["phase"] = "lobby"
        table_log(table, f"{username} declined the Final Showdown. No money moved.")
    elif action == "chat":
        require_seated()
        text = request.form.get("text", "").strip()[:300]
        if not text:
            raise PokerError("Type a message first.")
        table.setdefault("chat", []).append(
            {"sender": username, "text": text, "ts": time.time()}
        )
        table["chat"] = table["chat"][-100:]
        table["updated"] = time.time()
    else:
        raise PokerError("Unknown action.")


@app.post("/poker/table/<table_id>/action")
@login_required
def poker_table_action(table_id):
    action = request.form.get("action", "")
    wants_redirect = request.form.get("redirect") == "1"
    try:
        with state_transaction() as state:
            username, account = current_account(state)
            if account is None:
                session.clear()
                return redirect(url_for("login"))
            account["last_seen"] = time.time()
            table = state["tables"].get(table_id)
            if table is None:
                raise PokerError("This table no longer exists.")
            result = _poker_action(state, table, username, account, action)
            if result != "closed":
                process_bots(state, table)
            view = (
                {"closed": True}
                if result == "closed"
                else table_view(state, table, username)
            )
    except PokerError as error:
        if wants_redirect:
            flash(str(error), "error")
            return redirect(url_for("poker"))
        return jsonify({"error": str(error)}), 400
    if wants_redirect:
        return redirect(url_for("poker_table", table_id=table_id))
    return jsonify(view)


# =====================================================
# ROUTES: MESSAGES / ADMIN
# =====================================================

@app.route("/messages", methods=["GET", "POST"])
@login_required
def messages():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if request.method == "POST":
            text = request.form.get("message", "").strip()
            if account.get("admin"):
                recipient = find_username(
                    state, request.form.get("recipient", "").strip()
                )
            else:
                recipient = "ADMIN"
            if not text:
                flash("Message cannot be empty.", "error")
            elif recipient is None:
                flash("Recipient not found.", "error")
            else:
                state["messages"].append({
                    "sender": username,
                    "recipient": recipient,
                    "message": text,
                    "read": False,
                    "date": str(date.today()),
                })
                flash("Message sent.")
                return redirect(url_for("messages"))
        if account.get("admin"):
            visible = state["messages"]
        else:
            visible = [
                msg for msg in state["messages"]
                if msg["sender"].lower() == username.lower()
                or msg["recipient"].lower() == username.lower()
            ]
        for msg in visible:
            if msg["recipient"].lower() == username.lower():
                msg["read"] = True
        return render_template(
            "messages.html", account=account, messages=list(reversed(visible))
        )


@app.get("/tickets")
@login_required
def tickets():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        visible = [
            ticket for ticket in reversed(state.get("tickets", []))
            if account.get("admin") or ticket["username"] == username
        ]
        return render_template(
            "tickets.html",
            account=account,
            tickets=visible,
            bot_names={spec["username"] for spec in BOTS},
        )


@app.post("/tickets/create")
@login_required
def ticket_create():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        subject = request.form.get("subject", "").strip()[:120]
        text = request.form.get("message", "").strip()
        if subject and text:
            state.setdefault("tickets", []).append({
                "id": secrets.token_hex(4),
                "username": username,
                "subject": subject,
                "status": "open",
                "created": time.time(),
                "messages": [{
                    "sender": username, "text": text, "ts": time.time(),
                }],
            })
            flash("Ticket opened.")
    return redirect(url_for("tickets"))


@app.post("/tickets/<ticket_id>/reply")
@login_required
def ticket_reply(ticket_id):
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        ticket = next(
            (t for t in state.get("tickets", []) if t["id"] == ticket_id),
            None,
        )
        if ticket is None or not (
            account.get("admin") or ticket["username"] == username
        ):
            abort(404)
        action = request.form.get("action", "")
        text = request.form.get("message", "").strip()
        if account.get("admin") and action in (
                "reset_password", "reset_password_close"):
            new_password = request.form.get("new_password", "")
            target = state["accounts"].get(ticket["username"])
            if len(new_password) < 6:
                flash(
                    "New password must be at least 6 characters.",
                    "error",
                )
            elif target is None:
                flash("That player no longer exists.", "error")
            else:
                target["password"] = hash_password(new_password)
                target["must_reset_password"] = False
                target["banned"] = False
                ticket["messages"].append({
                    "sender": username,
                    "text": "Your password has been reset. "
                            "You can log in now.",
                    "ts": time.time(),
                })
                ticket["messages"].append({
                    "sender": ticket["username"],
                    "text": random.choice([
                        "thank you!! I'm back in 🙏",
                        "you're a lifesaver, thanks JamesWW2",
                        "YES it works now, thank you!!",
                    ]),
                    "ts": time.time(),
                })
                flash(
                    f"Password reset for {ticket['username']} "
                    "from their ticket."
                )
                if action == "reset_password_close":
                    ticket["status"] = "closed"
        elif account.get("admin") and action in ("close", "unban_close"):
            if text:
                ticket["messages"].append({
                    "sender": username, "text": text, "ts": time.time(),
                })
            if action == "unban_close":
                target = state["accounts"].get(ticket["username"])
                if target:
                    target["banned"] = False
                    ticket["messages"].append({
                        "sender": ticket["username"],
                        "text": random.choice(BOT_UNBAN_THANKS),
                        "ts": time.time(),
                    })
                    flash(f"{ticket['username']} unbanned.")
            ticket["status"] = "closed"
            flash("Ticket closed.")
        elif text and ticket["status"] == "open":
            ticket["messages"].append({
                "sender": username, "text": text, "ts": time.time(),
            })
            if account.get("admin"):
                bot_ticket_reply(state, ticket, text)
    return redirect(url_for("tickets"))


@app.post("/admin/server-test")
@login_required
def admin_server_test():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None or not account.get("admin"):
            abort(403)
        results = run_server_tests(state)
        state["server_test"] = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "by": username,
            "results": results,
        }
        problems = [r for r in results if not r["ok"]]
        if problems:
            flash(
                "⚠️ Server test found "
                f"{len(problems)} problem(s): "
                + "; ".join(
                    f"{r['name']} — {r['detail']}" for r in problems
                ),
                "error",
            )
        else:
            flash(
                f"✅ Server test passed — all {len(results)} checks OK. "
                "Everything looks good."
            )
    return redirect(url_for("admin") + "#server-settings")


@app.route("/admin", methods=["GET", "POST"])
@login_required
def admin():
    with state_transaction() as state:
        username, account = current_account(state)
        if account is None:
            session.clear()
            return redirect(url_for("login"))
        if not account.get("admin"):
            abort(403)
        if request.method == "POST":
            target_name = find_username(state, request.form.get("username", ""))
            action = request.form.get("action", "")
            try:
                global_amount = float(request.form.get("amount") or 0)
            except ValueError:
                global_amount = 0
            if action == "server_toggle":
                state["server_online"] = not state.get("server_online", True)
                _SERVER_STATUS_CACHE["online"] = state["server_online"]
                _SERVER_STATUS_CACHE["checked"] = time.time()
                if state["server_online"]:
                    flash("🟢 Server is now ONLINE.")
                else:
                    players, total = shutdown_refunds(state)
                    flash(
                        "🔴 Server is now OFFLINE — everyone in a game "
                        f"was kicked to the down screen in real time and "
                        f"{players} player(s) were refunded "
                        f"{money(total)} in bets."
                    )
                return redirect(url_for("admin"))
            if action == "server_message":
                message = request.form.get("server_message", "").strip()
                if message:
                    state["server_message"] = message[:300]
                    _SERVER_STATUS_CACHE["message"] = state["server_message"]
                    _SERVER_STATUS_CACHE["checked"] = time.time()
                    flash("Server down message saved.")
                return redirect(url_for("admin"))
            if action == "set_jackpot" and global_amount > 0:
                state["jackpot_amount"] = global_amount
                state["jackpot_updated"] = time.time()
                flash(f"🎡 Jackpot set to {money(global_amount)}.")
                return redirect(url_for("admin"))
            if action == "community_pool_add" and global_amount > 0:
                if float(state.get("community_pool") or 0) <= 0:
                    state["community_claims"] = {}
                state["community_pool"] = round(
                    float(state.get("community_pool") or 0)
                    + global_amount, 2
                )
                flash(
                    f"💰 Added {money(global_amount)} to the community "
                    f"pool — it's now {money(state['community_pool'])}. "
                    "Players can each take up to $50,000."
                )
                return redirect(url_for("admin"))
            if action == "give_everyone_money" and global_amount > 0:
                for other in state["accounts"].values():
                    other["balance"] = round(
                        other["balance"] + global_amount, 2
                    )
                flash(
                    f"Gave {money(global_amount)} to every player "
                    f"({len(state['accounts'])} accounts)."
                )
                return redirect(url_for("admin"))
            if action == "give_everyone_lootbox":
                for other in state["accounts"].values():
                    other["free_lootboxes"] = (
                        int(other.get("free_lootboxes") or 0) + 1
                    )
                flash("Gave every player a free lootbox spin 🎁")
                return redirect(url_for("admin"))
            if action == "milestone_add_win":
                record_result(state, username, "win")
                # record_result also bumped the admin's streak; undo that part
                account["win_streak"] = max(
                    0, int(account.get("win_streak") or 0) - 1
                )
                flash(
                    f"Community wins: {state.get('community_wins', 0)}"
                    f"/{COMMUNITY_MILESTONE_WINS}"
                )
                return redirect(url_for("admin"))
            if action == "milestone_reset":
                state["community_wins"] = 0
                state["milestone_claimed"] = False
                flash("Community milestone reset.")
                return redirect(url_for("admin"))
            if action == "undo_wipe":
                backup = state.get("wipe_backup")
                if not backup or time.time() - backup.get("ts", 0) \
                        > WIPE_UNDO_SECONDS:
                    state.pop("wipe_backup", None)
                    flash(
                        "Undo expired — the wipe is permanent now.",
                        "error",
                    )
                    return redirect(url_for("admin"))
                restored = copy.deepcopy(backup["data"])
                state.clear()
                state.update(restored)
                normalize_state(state)
                flash(
                    "↩️ Hard wipe undone — all player data restored."
                )
                return redirect(url_for("admin"))
            if action in ("abuse_surge", "abuse_10x", "abuse_golden",
                          "abuse_lootbox", "abuse_jackpot",
                          "abuse_token", "abuse_mega", "abuse_free"):
                chat = state.setdefault("global_chat", [])
                def announce(text):
                    chat.append({"sender": "ADMIN", "text": text,
                                 "ts": time.time()})
                if action in ("abuse_surge", "abuse_mega"):
                    state["abuse_surge_until"] = time.time() + 1800
                    state["bot_online_target"] = 1080
                    announce("😈 ADMIN ABUSE SURGE! 1,000+ players "
                             "flooding in!")
                if action in ("abuse_10x", "abuse_mega"):
                    state["abuse_10x_until"] = time.time() + 900
                    announce("😈 ADMIN ABUSE! 10x PAYOUTS for "
                             "15 minutes!")
                if action in ("abuse_golden", "abuse_mega"):
                    state["golden_until"] = time.time() + 3600
                    announce("🌟 GOLDEN HOUR! All payouts DOUBLED!")
                if action in ("abuse_lootbox", "abuse_mega"):
                    for other in state["accounts"].values():
                        other["free_lootboxes"] = int(
                            other.get("free_lootboxes") or 0) + 1
                    announce("😈 ADMIN ABUSE! Free lootbox for "
                             "everyone!")
                if action in ("abuse_jackpot", "abuse_mega"):
                    state["jackpot_amount"] = float(
                        state.get("jackpot_amount") or 0) + 100000000
                    announce("😈 ADMIN ABUSE! Jackpot +$100,000,000!")
                if action in ("abuse_token", "abuse_mega"):
                    for other in state["accounts"].values():
                        other["pirate_tokens"] = int(
                            other.get("pirate_tokens") or 0) + 1
                    announce("😈 ADMIN ABUSE! Pirate Token for "
                             "everyone!")
                if action in ("abuse_free", "abuse_mega"):
                    state["abuse_free_until"] = time.time() + 120
                    announce("😈 ADMIN ABUSE! EVERYTHING IS FREE "
                             "+ 50,000x PROFITS for 2 minutes!")
                if action == "abuse_mega":
                    state["admin_abuse"] = {
                        "active": True, "amount": 1000000,
                        "claimed": [], "started": time.time(),
                    }
                    announce("☠️ MEGA ADMIN ABUSE!!! $1M claim "
                             "prompt for everyone!")
                state["global_chat"] = chat[-100:]
                flash(f"😈 Admin abuse fired: {action}")
                return redirect(url_for("admin"))
            if action == "admin_abuse":
                state["admin_abuse"] = {
                    "active": True, "amount": 1000000,
                    "claimed": [], "started": time.time(),
                }
                flash(
                    "😈 ADMIN ABUSE started — everyone gets a "
                    "one-time $1,000,000 claim prompt."
                )
                return redirect(url_for("admin"))
            if action == "enable_bots":
                state["bots_disabled"] = False
                ensure_bots(state)
                flash("Background players are back on.")
                return redirect(url_for("admin"))
            if action == "hard_wipe":
                if request.form.get("confirm_wipe", "").strip() != "WIPE":
                    flash(
                        "Hard wipe cancelled — type WIPE to confirm.",
                        "error",
                    )
                    return redirect(url_for("admin"))
                keep_name = find_username(
                    state, request.form.get("keep_admin", "")
                )
                if keep_name is None or not state["accounts"][
                    keep_name
                ].get("admin"):
                    flash(
                        "Pick an admin account to keep.", "error"
                    )
                    return redirect(url_for("admin"))
                kept = state["accounts"][keep_name]
                fresh_account = default_account(
                    keep_name,
                    kept["password"],
                    admin=True,
                    vip=bool(kept.get("vip")),
                    godly=bool(kept.get("godly")),
                    avatar=kept.get("avatar", ""),
                    display_name=kept.get("display_name", ""),
                    bio=kept.get("bio", ""),
                    banner=kept.get("banner", "black-gold"),
                    favorite=kept.get("favorite", ""),
                )
                erased = len(state["accounts"]) - 1
                backup_data = copy.deepcopy({
                    key: value for key, value in state.items()
                    if key != "wipe_backup"
                })
                state.clear()
                state.update({
                    "accounts": {keep_name: fresh_account},
                    "messages": [],
                    "games": {},
                    "tables": {},
                    "community_wins": 0,
                    "milestone_claimed": False,
                    "tickets": [],
                    "jackpot_amount": JACKPOT_START,
                    "jackpot_updated": time.time(),
                    "jackpot_history": [],
                    "community_pool": 0,
                    "community_claims": {},
                    "server_online": True,
                    "server_message": (
                        "The casino is down for maintenance. "
                        "Check back soon!"
                    ),
                    "bots_disabled": True,
                    "wipe_backup": {
                        "ts": time.time(),
                        "data": backup_data,
                    },
                })
                normalize_state(state)
                flash(
                    f"☠️ HARD WIPE DONE. Erased {erased} account(s) "
                    f"and all player data. Kept admin: {keep_name} "
                    "(balance reset to $1,000). "
                    "↩️ Undo is available for 1 hour in the "
                    "Admin Panel."
                )
                return redirect(url_for("admin"))
            if action == "close_all_tables":
                count = len(state.get("tables", {}))
                for table in list(state.get("tables", {}).values()):
                    refund_unsettled(state, table)
                state["tables"] = {}
                flash(f"Closed {count} table(s); unsettled bets refunded.")
                return redirect(url_for("admin"))
            if target_name is None:
                flash("Player not found.", "error")
                return redirect(url_for("admin"))
            target = state["accounts"][target_name]
            try:
                amount = float(request.form.get("amount") or 0)
            except ValueError:
                amount = 0

            if action == "add_money" and amount > 0:
                target["balance"] += amount
                flash(f"Added {money(amount)} to {target_name}.")
            elif action == "remove_money" and amount > 0:
                target["balance"] = max(0, target["balance"] - amount)
                flash(f"Removed {money(amount)} from {target_name}.")
            elif action == "reset_balance":
                target["balance"] = 1000
                flash(f"Reset {target_name}'s balance to $1,000.")
            elif action == "give_powerup":
                item_id = request.form.get("item_id", "")
                count = int(amount) if amount >= 1 else 1
                if item_id not in POWERUPS or count > 1000:
                    flash("Invalid power-up or amount.", "error")
                elif POWERUPS[item_id]["vip_only"] and not target.get("vip"):
                    flash("That power-up can only be used by VIP members.", "error")
                else:
                    target["inventory"][item_id] = (
                        target["inventory"].get(item_id, 0) + count
                    )
                    flash(f"Gave {count} {POWERUPS[item_id]['name']} to {target_name}.")
            elif action == "grant_vip":
                if target.get("vip"):
                    flash("Player already has VIP.")
                else:
                    target["vip"] = True
                    target["vip_purchase_date"] = str(date.today())
                    flash(f"VIP granted to {target_name}.")
            elif action == "give_pirate_token":
                target["pirate_tokens"] = (
                    int(target.get("pirate_tokens") or 0) + 1
                )
                flash(f"🏴‍☠️ Gave a Pirate Token to {target_name}.")
            elif action == "give_free_lootbox":
                target["free_lootboxes"] = (
                    int(target.get("free_lootboxes") or 0) + 1
                )
                flash(f"🎁 Gave a free lootbox spin to {target_name}.")
            elif action == "give_vbucks" and amount > 0:
                give_vbuck_card(target, int(amount))
                flash(f"Gave a {int(amount):,} V-Bucks Card to {target_name}.")
            elif action == "reset_streak":
                target["win_streak"] = 0
                flash(f"Reset {target_name}'s win streak.")
            elif action == "message_player":
                text = request.form.get("admin_message", "").strip()
                if not text:
                    flash("Type a message first.", "error")
                else:
                    state["messages"].append({
                        "sender": username,
                        "recipient": target_name,
                        "message": text,
                        "read": False,
                        "date": str(date.today()),
                    })
                    flash(f"Message sent to {target_name}.")
            elif action == "clear_loan":
                target["loan_debt"] = 0
                flash(f"Cleared {target_name}'s loan debt.")
            elif action in ("grant_admin", "revoke_admin"):
                if username not in ("ADMIN", "JamesWW2"):
                    flash(
                        "Only the main ADMIN account can grant or "
                        "revoke admin.",
                        "error",
                    )
                elif target_name == "ADMIN":
                    flash("The main ADMIN account always stays admin.",
                          "error")
                elif action == "grant_admin":
                    target["admin"] = True
                    flash(
                        f"🛠️ {target_name} is now an admin — it stays "
                        "until you revoke it. They may need to log in "
                        "again to see the Admin Panel."
                    )
                else:
                    target["admin"] = False
                    flash(f"{target_name}'s admin was revoked.")
            elif action == "grant_admin_ticket":
                target["pending_admin_ticket"] = True
                flash(
                    f"🎟️ Secret ADMIN ticket planted for "
                    f"{target_name} — their next scratch card "
                    "will surprise them."
                )
            elif action == "grant_godly":
                target["godly"] = True
                target["vip"] = True
                flash(f"✨ {target_name} is now GODLY (50,000x payouts).")
            elif action == "revoke_godly":
                target["godly"] = False
                flash(f"GODLY revoked for {target_name}.")
            elif action == "toggle_force_win":
                target["force_win"] = not target.get("force_win")
                flash(
                    f"Force Win {'ON' if target['force_win'] else 'OFF'} "
                    f"for {target_name}."
                )
            elif action == "revoke_vip":
                if not target.get("vip"):
                    flash("That player does not have VIP.", "error")
                else:
                    target["vip"] = False
                    target["balance"] += 25000
                    target["vip_revocation_notice"] = (
                        "Your VIP membership has been revoked by an admin. "
                        "You have received a $25,000 refund."
                    )
                    flash(f"VIP revoked for {target_name}; $25,000 refunded.")
            elif action == "reset_password":
                new_password = request.form.get("new_password", "")
                if len(new_password) < 6:
                    flash("New password must be at least 6 characters.", "error")
                else:
                    target["password"] = hash_password(new_password)
                    target["must_reset_password"] = False
                    flash(f"Password reset for {target_name}.")
            elif action == "ban" and target_name not in ("ADMIN", "JamesWW2"):
                target["banned"] = True
                if target.get("bot"):
                    bot_open_ban_ticket(state, target_name)
                    flash(
                        f"{target_name} banned — they opened a ticket "
                        "to argue about it. Check 🎟️ Tickets."
                    )
                else:
                    flash(f"{target_name} banned.")
            elif action == "unban":
                target["banned"] = False
                if target.get("bot"):
                    for ticket in state.get("tickets", []):
                        if ticket["username"] == target_name \
                                and ticket["status"] == "open":
                            ticket["messages"].append({
                                "sender": target_name,
                                "text": random.choice(BOT_UNBAN_THANKS),
                                "ts": time.time(),
                            })
                flash(f"{target_name} unbanned.")
            elif action == "delete" and target_name not in ("ADMIN", "JamesWW2"):
                del state["accounts"][target_name]
                state["games"].pop(target_name, None)
                cleanup_user_references(state, target_name)
                state["messages"] = [
                    msg for msg in state["messages"]
                    if msg["sender"].lower() != target_name.lower()
                    and msg["recipient"].lower() != target_name.lower()
                ]
                flash(f"{target_name} deleted.")
            else:
                flash(f"Invalid admin action: {action or '(no button value received)'}", "error")
            return redirect(url_for("admin"))

        all_players = [
            {
                "name": name,
                "account": other,
                "online": is_online(other),
                "last_online": last_online_text(other),
            }
            for name, other in sorted(state["accounts"].items())
        ]
        query = request.args.get("q", "").strip().lower()
        if query:
            players = [
                pl for pl in all_players
                if query in pl["name"].lower()
            ][:60]
        else:
            # Admins and humans first, then a sample — page stays fast
            # with 1,250+ accounts. Search finds anyone.
            players = sorted(
                all_players,
                key=lambda pl: (
                    not pl["account"].get("admin"),
                    bool(pl["account"].get("bot")),
                    pl["name"].lower(),
                ),
            )[:60]
        stats = {
            "accounts": len(all_players),
            "total_balance": round(
                sum(p["account"].get("balance", 0) for p in players), 2
            ),
            "vip_count": sum(
                1 for p in players if p["account"].get("vip")
            ),
            "community_wins": int(state.get("community_wins") or 0),
            "milestone_goal": COMMUNITY_MILESTONE_WINS,
            "milestone_claimed": bool(state.get("milestone_claimed")),
            "open_tables": len(state.get("tables", {})),
            "open_tickets": sum(
                1 for t in state.get("tickets", [])
                if t.get("status") == "open"
            ),
            "server_online": bool(state.get("server_online", True)),
            "server_message": state.get("server_message", ""),
            "community_pool": float(state.get("community_pool") or 0),
            "pirate_tokens": sum(
                int(p["account"].get("pirate_tokens") or 0) for p in players
            ),
        }
        return render_template(
            "admin.html",
            account=account,
            players=players,
            stats=stats,
            powerups=POWERUPS,
            server_test=state.get("server_test"),
            wipe_minutes_left=wipe_backup_minutes_left(state),
            activity_history=state.get("activity_history", []),
            activity_now=int(state.get("bot_online_target") or 0),
        )


# Sync the ADMIN password from the environment once at startup (if set).
try:
    sync_admin_password_from_env()
except Exception:
    # Don't prevent the web service from booting if the DB is briefly
    # unavailable; /healthz and the first request will surface the error.
    app.logger.exception("Could not sync ADMIN_PASSWORD at startup")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
