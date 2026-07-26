from __future__ import annotations

import hmac
import html
import json
import secrets
import urllib.parse
from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Mapping, Optional, Sequence

from realty_radar.config import Config, validate_config
from realty_radar.filters import apply_filters
from realty_radar.models import SearchProfile
from realty_radar.personalization import PersonalizedRanker
from realty_radar.profiles import profile_from_mapping, profile_to_mapping
from realty_radar.ranking import rank_listing
from realty_radar.storage import Storage

MAX_FORM_BYTES = 64 * 1024
FEEDBACK_ACTIONS = {
    "like": "Нравится",
    "dislike": "Не подходит",
    "hide": "Скрыть",
    "seen": "Уже видел",
}


class WebApplication:
    def __init__(self, config: Config, storage: Storage):
        self.config = config
        self.storage = storage
        self.csrf_token = secrets.token_urlsafe(32)
        self.ranker = PersonalizedRanker(
            storage=storage,
            min_samples=config.personalization.min_samples,
            max_blend=config.personalization.max_blend,
            learning_rate=config.personalization.learning_rate,
            epochs=config.personalization.epochs,
        )

    def make_server(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
    ) -> HTTPServer:
        app = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                app.handle_get(self)

            def do_POST(self) -> None:
                app.handle_post(self)

            def log_message(self, format_value: str, *args: Any) -> None:
                return

        return HTTPServer(
            (host or self.config.web.host, port or self.config.web.port),
            Handler,
        )

    def handle_get(self, request: BaseHTTPRequestHandler) -> None:
        if not self._authorized(request):
            self._unauthorized(request)
            return
        parsed = urllib.parse.urlparse(request.path)
        if parsed.path == "/healthz":
            self._json(request, {"ok": self.storage.quick_check() == "ok"})
            return
        if parsed.path == "/api/status":
            profiles = self.storage.effective_profiles(self.config.profiles)
            latest_run = self.storage.latest_run()
            self._json(
                request,
                {
                    "database": self.storage.connection.dialect,
                    "metrics": self.storage.operational_metrics(
                        [profile.id for profile in profiles if profile.enabled]
                    ),
                    "latest_run": (
                        vars(latest_run) if latest_run is not None else None
                    ),
                },
            )
            return
        if parsed.path == "/":
            query = urllib.parse.parse_qs(parsed.query)
            self._html(request, self._dashboard(str(_first(query, "profile") or "")))
            return
        if parsed.path == "/profiles":
            self._html(request, self._profiles_page())
            return
        if parsed.path == "/profiles/new":
            self._html(request, self._profile_form(None))
            return
        if parsed.path.startswith("/profiles/"):
            profile_id = urllib.parse.unquote(parsed.path[len("/profiles/") :])
            profile = self._find_profile(profile_id)
            if profile is None:
                self._error(request, HTTPStatus.NOT_FOUND, "Профиль не найден")
                return
            self._html(request, self._profile_form(profile))
            return
        self._error(request, HTTPStatus.NOT_FOUND, "Страница не найдена")

    def handle_post(self, request: BaseHTTPRequestHandler) -> None:
        if not self._authorized(request):
            self._unauthorized(request)
            return
        try:
            form = self._read_form(request)
            self._check_csrf(request, form)
            parsed = urllib.parse.urlparse(request.path)
            if parsed.path == "/feedback":
                self._save_feedback(form)
                self._redirect(
                    request,
                    "/?profile={}".format(
                        urllib.parse.quote(str(_first(form, "profile_id") or ""))
                    ),
                )
                return
            if parsed.path == "/profiles":
                self._save_profile(form, original_id="")
                self._redirect(request, "/profiles")
                return
            if parsed.path.startswith("/profiles/"):
                original_id = urllib.parse.unquote(parsed.path[len("/profiles/") :])
                self._save_profile(form, original_id=original_id)
                self._redirect(request, "/profiles")
                return
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            self._error(request, HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._error(request, HTTPStatus.NOT_FOUND, "Действие не найдено")

    def _dashboard(self, requested_profile: str) -> str:
        profiles = self.storage.effective_profiles(self.config.profiles)
        profile = next(
            (item for item in profiles if item.id == requested_profile),
            profiles[0] if profiles else None,
        )
        if profile is None:
            return self._layout("Обзор", "<p>Создайте первый профиль.</p>")
        listings = []
        for item in self.storage.recent_listings(profile.id, limit=200):
            if item.feedback_action == "hide":
                continue
            decision = apply_filters(item.listing, profile.filters)
            if not decision.accepted:
                continue
            score = rank_listing(item.listing, profile.ranking, profile.filters)
            if self.config.personalization.enabled:
                score = self.ranker.rerank(profile.id, score)
            listings.append((score.total, item))
        listings.sort(key=lambda pair: pair[0], reverse=True)
        listings = listings[:50]
        model = self.storage.get_ranking_model(profile.id)
        latest = self.storage.latest_run()
        profile_links = "".join(
            '<a class="chip {}" href="/?profile={}">{}</a>'.format(
                "active" if item.id == profile.id else "",
                urllib.parse.quote(item.id),
                html.escape(item.name),
            )
            for item in profiles
        )
        cards = "".join(
            self._listing_card(
                profile,
                item.entity_id,
                item.listing,
                item.feedback_action,
                score,
            )
            for score, item in listings
        )
        status = latest.status if latest is not None else "never"
        body = """
        <section class="hero">
          <div><span class="eyebrow">REALTY RADAR</span>
          <h1>Покупка без информационного шума</h1>
          <p>Новые объекты, качество источников и ваши сигналы — в одном месте.</p></div>
          <div class="status"><span class="dot {status}"></span>
          <strong>{status}</strong><small>последний цикл</small></div>
        </section>
        <section class="summary">
          <div><b>{objects}</b><span>объектов</span></div>
          <div><b>{feedback}</b><span>оценок</span></div>
          <div><b>{samples}</b><span>примеров модели</span></div>
          <div><b>{queue}</b><span>задач в очереди</span></div>
        </section>
        <nav class="chips">{profile_links}</nav>
        <section class="section-head"><div><span class="eyebrow">ПОСЛЕДНИЕ</span>
        <h2>{profile_name}</h2></div><a class="secondary" href="/profiles">Настроить профили</a></section>
        <section class="grid">{cards}</section>
        """.format(
            status=html.escape(status),
            objects=len(listings),
            feedback=sum(1 for _, item in listings if item.feedback_action),
            samples=model.sample_count if model else 0,
            queue=self.storage.operational_metrics([profile.id])["queued_jobs"],
            profile_links=profile_links,
            profile_name=html.escape(profile.name),
            cards=cards or '<p class="empty">Объявлений пока нет.</p>',
        )
        return self._layout("Обзор", body)

    def _listing_card(
        self,
        profile: SearchProfile,
        entity_id: int,
        listing: Any,
        action: str,
        score: float,
    ) -> str:
        price = "{:,} ₽".format(listing.price).replace(",", " ")
        details = " · ".join(
            part
            for part in (
                "{} комн.".format(listing.rooms) if listing.rooms is not None else "",
                "{} м²".format(listing.area) if listing.area is not None else "",
                "{} мин до метро".format(listing.transit_minutes)
                if listing.transit_minutes is not None
                else "",
            )
            if part
        )
        metro = str(listing.attributes.get("nearest_metro") or "")
        buttons = "".join(
            """
            <button name="action" value="{value}" class="feedback {selected}"
              aria-label="{label}">{label}</button>
            """.format(
                value=value,
                selected="selected" if action == value else "",
                label=html.escape(label),
            )
            for value, label in FEEDBACK_ACTIONS.items()
        )
        safe_url = (
            html.escape(listing.url, quote=True)
            if listing.url.startswith(("https://", "http://localhost"))
            else ""
        )
        title = (
            '<a href="{}" rel="noopener noreferrer">{}</a>'.format(
                safe_url, html.escape(listing.title)
            )
            if safe_url
            else html.escape(listing.title)
        )
        return """
        <article class="card" data-testid="listing-card">
          <div class="card-top"><span>{source}</span><span>{district}</span>
          <b>{score:.1f}</b></div>
          <h3>{title}</h3><div class="price">{price}</div>
          <p>{details}</p><p class="address">{address}</p>
          {metro}
          <form method="post" action="/feedback" class="feedback-row">
            <input type="hidden" name="csrf" value="{csrf}">
            <input type="hidden" name="profile_id" value="{profile_id}">
            <input type="hidden" name="entity_id" value="{entity_id}">
            {buttons}
          </form>
        </article>
        """.format(
            source=html.escape(listing.source),
            district=html.escape(listing.district),
            title=title,
            price=price,
            details=html.escape(details),
            address=html.escape(listing.address),
            metro=(
                '<p class="metro">Ⓜ {}</p>'.format(html.escape(metro)) if metro else ""
            ),
            csrf=self.csrf_token,
            profile_id=html.escape(profile.id, quote=True),
            entity_id=entity_id,
            buttons=buttons,
            score=score,
        )

    def _profiles_page(self) -> str:
        rows = "".join(
            """
            <a class="profile-row" href="/profiles/{profile_id}">
              <span><b>{name}</b><small>{profile_id}</small></span>
              <span class="badge">{status}</span>
            </a>
            """.format(
                profile_id=urllib.parse.quote(profile.id),
                name=html.escape(profile.name),
                status="включён" if profile.enabled else "выключен",
            )
            for profile in self.storage.effective_profiles(self.config.profiles)
        )
        return self._layout(
            "Профили",
            """
            <section class="section-head"><div><span class="eyebrow">НАСТРОЙКИ</span>
            <h1>Профили поиска</h1></div><a class="primary" href="/profiles/new">Новый профиль</a></section>
            <section class="profiles">{}</section>
            """.format(rows),
        )

    def _profile_form(self, profile: Optional[SearchProfile]) -> str:
        value = (
            profile_to_mapping(profile)
            if profile is not None
            else {
                "id": "",
                "name": "",
                "enabled": True,
                "filters": {"cities": ["Москва"], "property_types": ["flat"]},
                "ranking": {},
            }
        )
        return self._layout(
            "Редактор профиля",
            """
            <section class="section-head"><div><span class="eyebrow">ПРОФИЛЬ</span>
            <h1>{heading}</h1></div></section>
            <form method="post" action="{action}" class="editor">
              <input type="hidden" name="csrf" value="{csrf}">
              <label>ID<input name="id" required maxlength="64" value="{profile_id}" {readonly}></label>
              <label>Название<input name="name" required maxlength="120" value="{name}"></label>
              <label class="check"><input type="checkbox" name="enabled" value="1" {checked}> Профиль включён</label>
              <label>Фильтры JSON<textarea name="filters_json" rows="14">{filters}</textarea></label>
              <label>Ranking JSON<textarea name="ranking_json" rows="12">{ranking}</textarea></label>
              <button class="primary" type="submit">Сохранить профиль</button>
            </form>
            """.format(
                heading=html.escape(str(value["name"]) or "Новый профиль"),
                action=(
                    "/profiles/{}".format(urllib.parse.quote(str(value["id"])))
                    if profile is not None
                    else "/profiles"
                ),
                csrf=self.csrf_token,
                profile_id=html.escape(str(value["id"]), quote=True),
                readonly="readonly" if profile is not None else "",
                name=html.escape(str(value["name"]), quote=True),
                checked="checked" if value["enabled"] else "",
                filters=html.escape(
                    json.dumps(value["filters"], ensure_ascii=False, indent=2)
                ),
                ranking=html.escape(
                    json.dumps(value["ranking"], ensure_ascii=False, indent=2)
                ),
            ),
        )

    def _save_feedback(self, form: Mapping[str, Sequence[str]]) -> None:
        profile_id = str(_required(form, "profile_id"))
        if self._find_profile(profile_id) is None:
            raise ValueError("Профиль не найден")
        entity_id = int(_required(form, "entity_id"))
        action = str(_required(form, "action"))
        self.storage.record_feedback(profile_id, entity_id, action)
        self.storage.enqueue_job(
            "train_reranker",
            {"profile_id": profile_id},
        )

    def _save_profile(
        self,
        form: Mapping[str, Sequence[str]],
        original_id: str,
    ) -> None:
        profile_id = str(_required(form, "id")).strip()
        if not profile_id or len(profile_id) > 64:
            raise ValueError("Некорректный ID профиля")
        if original_id and profile_id != original_id:
            raise ValueError("ID существующего профиля менять нельзя")
        if not original_id and self._find_profile(profile_id) is not None:
            raise ValueError("Профиль с таким ID уже существует")
        filters = json.loads(str(_required(form, "filters_json")))
        ranking = json.loads(str(_required(form, "ranking_json")))
        if not isinstance(filters, dict) or not isinstance(ranking, dict):
            raise ValueError("Фильтры и ranking должны быть JSON-объектами")
        candidate = profile_from_mapping(
            {
                "id": profile_id,
                "name": str(_required(form, "name")).strip(),
                "enabled": "enabled" in form,
                "filters": filters,
                "ranking": ranking,
            }
        )
        profiles = [
            profile
            for profile in self.storage.effective_profiles(self.config.profiles)
            if profile.id != profile_id
        ]
        profiles.append(candidate)
        validate_config(replace(self.config, profiles=tuple(profiles)))
        self.storage.save_profile(candidate)
        self.storage.enqueue_job("train_reranker", {"profile_id": profile_id})

    def _find_profile(self, profile_id: str) -> Optional[SearchProfile]:
        return next(
            (
                profile
                for profile in self.storage.effective_profiles(self.config.profiles)
                if profile.id == profile_id
            ),
            None,
        )

    def _authorized(self, request: BaseHTTPRequestHandler) -> bool:
        token = self.config.web.admin_token
        if not token:
            return True
        provided = request.headers.get("Authorization", "")
        expected = "Bearer {}".format(token)
        return hmac.compare_digest(provided, expected)

    def _check_csrf(
        self,
        request: BaseHTTPRequestHandler,
        form: Mapping[str, Sequence[str]],
    ) -> None:
        token = str(_first(form, "csrf") or "")
        if not hmac.compare_digest(token, self.csrf_token):
            raise ValueError("CSRF-проверка не пройдена")
        origin = request.headers.get("Origin")
        if origin:
            origin_host = urllib.parse.urlparse(origin).netloc
            if not hmac.compare_digest(origin_host, request.headers.get("Host", "")):
                raise ValueError("Origin не совпадает с Host")

    def _read_form(
        self, request: BaseHTTPRequestHandler
    ) -> Mapping[str, Sequence[str]]:
        content_type = request.headers.get("Content-Type", "")
        if not content_type.startswith("application/x-www-form-urlencoded"):
            raise ValueError("Поддерживаются только HTML-формы")
        length = int(request.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_FORM_BYTES:
            raise ValueError("Некорректный размер формы")
        return urllib.parse.parse_qs(
            request.rfile.read(length).decode("utf-8"),
            keep_blank_values=True,
            max_num_fields=50,
        )

    def _layout(self, title: str, body: str) -> str:
        return """<!doctype html>
        <html lang="ru"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>{title} · Realty Radar</title><style>{css}</style></head>
        <body><header><a class="brand" href="/">REALTY<span>RADAR</span></a>
        <nav><a href="/">Обзор</a><a href="/profiles">Профили</a>
        <a href="/api/status">API</a></nav></header>
        <main>{body}</main><footer>Compliance-first · без обхода антибот-защиты</footer>
        </body></html>""".format(
            title=html.escape(title),
            css=_CSS,
            body=body,
        )

    def _html(
        self,
        request: BaseHTTPRequestHandler,
        body: str,
        status: HTTPStatus = HTTPStatus.OK,
    ) -> None:
        raw = body.encode("utf-8")
        request.send_response(status)
        request.send_header("Content-Type", "text/html; charset=utf-8")
        request.send_header("Content-Length", str(len(raw)))
        request.send_header("Cache-Control", "no-store")
        request.send_header("X-Content-Type-Options", "nosniff")
        request.send_header("X-Frame-Options", "DENY")
        request.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
        )
        request.end_headers()
        request.wfile.write(raw)

    def _json(
        self,
        request: BaseHTTPRequestHandler,
        value: Mapping[str, Any],
    ) -> None:
        raw = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
        request.send_response(HTTPStatus.OK)
        request.send_header("Content-Type", "application/json; charset=utf-8")
        request.send_header("Content-Length", str(len(raw)))
        request.send_header("Cache-Control", "no-store")
        request.end_headers()
        request.wfile.write(raw)

    def _redirect(self, request: BaseHTTPRequestHandler, location: str) -> None:
        request.send_response(HTTPStatus.SEE_OTHER)
        request.send_header("Location", location)
        request.end_headers()

    def _error(
        self,
        request: BaseHTTPRequestHandler,
        status: HTTPStatus,
        message: str,
    ) -> None:
        self._html(
            request,
            self._layout(
                str(status.value),
                '<section class="error"><h1>{}</h1><p>{}</p></section>'.format(
                    status.value, html.escape(message)
                ),
            ),
            status=status,
        )

    def _unauthorized(self, request: BaseHTTPRequestHandler) -> None:
        request.send_response(HTTPStatus.UNAUTHORIZED)
        request.send_header("WWW-Authenticate", "Bearer")
        request.send_header("Content-Length", "0")
        request.end_headers()


def _first(values: Mapping[str, Sequence[str]], key: str) -> Optional[str]:
    items = values.get(key)
    return str(items[0]) if items else None


def _required(values: Mapping[str, Sequence[str]], key: str) -> str:
    value = _first(values, key)
    if value is None:
        raise ValueError("Отсутствует поле '{}'".format(key))
    return value


_CSS = """
:root{--bg:#f4f1ea;--ink:#17221b;--muted:#6f766f;--line:#d8d5cc;--accent:#ff5a36;--green:#194d38;--card:#fffdf8}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 Inter,Arial,sans-serif}
header{height:68px;display:flex;align-items:center;justify-content:space-between;padding:0 5vw;border-bottom:1px solid var(--line);background:#f8f6f0}
.brand{font-weight:900;letter-spacing:-1px;color:var(--ink);text-decoration:none}.brand span{color:var(--accent)}
nav{display:flex;gap:24px}nav a{color:var(--ink);text-decoration:none;font-weight:700}main{width:min(1180px,90vw);margin:0 auto;padding:52px 0 80px}
.hero{display:flex;justify-content:space-between;gap:40px;align-items:end;padding:42px;background:var(--green);color:white;border-radius:24px}
.hero h1{font-size:clamp(36px,6vw,76px);line-height:.95;letter-spacing:-4px;max-width:800px;margin:12px 0 18px}.hero p{color:#c9d8cf;font-size:18px}
.eyebrow{font-size:12px;font-weight:900;letter-spacing:2px;color:var(--accent)}.status{min-width:140px;border:1px solid #ffffff30;border-radius:16px;padding:18px;display:grid;grid-template-columns:18px 1fr;align-items:center}
.status small{grid-column:2;color:#b7c8be}.dot{width:10px;height:10px;border-radius:50%;background:#f2b84b}.dot.success{background:#6fe09c}.dot.failed{background:#ff6b5a}
.summary{display:grid;grid-template-columns:repeat(4,1fr);margin:24px 0;border:1px solid var(--line);border-radius:18px;background:var(--card)}
.summary div{padding:22px;border-right:1px solid var(--line)}.summary div:last-child{border:0}.summary b{display:block;font-size:30px}.summary span,.card-top,.address{color:var(--muted)}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin:28px 0}.chip{padding:8px 13px;background:#e8e5dc;border-radius:999px;text-decoration:none;color:var(--ink)}.chip.active{background:var(--ink);color:white}
.section-head{display:flex;justify-content:space-between;align-items:end;margin:52px 0 22px}.section-head h1,.section-head h2{font-size:38px;letter-spacing:-1.5px;margin:4px 0}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.card{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:24px}.card-top{display:flex;justify-content:space-between;font-size:12px;text-transform:uppercase}
.card h3{font-size:22px;margin:18px 0 4px}.card h3 a{color:var(--ink)}.price{font-size:28px;font-weight:900}.metro{color:var(--green);font-weight:700}
.feedback-row{display:flex;gap:7px;flex-wrap:wrap;margin-top:22px}.feedback{border:1px solid var(--line);background:white;border-radius:10px;padding:8px 10px;cursor:pointer}.feedback.selected{background:var(--ink);color:white}
.primary,.secondary{display:inline-block;border:0;border-radius:12px;padding:12px 18px;text-decoration:none;font-weight:800;cursor:pointer}.primary{background:var(--accent);color:white}.secondary{background:white;color:var(--ink);border:1px solid var(--line)}
.profiles{background:var(--card);border:1px solid var(--line);border-radius:18px;overflow:hidden}.profile-row{display:flex;justify-content:space-between;padding:20px 24px;border-bottom:1px solid var(--line);text-decoration:none;color:var(--ink)}.profile-row small{display:block;color:var(--muted)}.badge{background:#e6eee9;padding:5px 10px;border-radius:999px;height:max-content}
.editor{max-width:780px;display:grid;gap:18px}.editor label{display:grid;gap:7px;font-weight:800}.editor input,.editor textarea{width:100%;padding:12px;border:1px solid var(--line);border-radius:10px;background:white;font:14px/1.5 monospace}.editor .check{display:flex;grid-auto-flow:column;justify-content:start}.editor .check input{width:auto}
.empty,.error{padding:40px;background:var(--card);border-radius:18px}footer{padding:30px 5vw;border-top:1px solid var(--line);color:var(--muted)}
@media(max-width:760px){header{padding:0 4vw}header nav{gap:12px}.hero{align-items:start;flex-direction:column;padding:28px}.hero h1{letter-spacing:-2px}.summary{grid-template-columns:repeat(2,1fr)}.summary div:nth-child(2){border-right:0}.grid{grid-template-columns:1fr}.section-head{align-items:start;flex-direction:column;gap:12px}}
"""
