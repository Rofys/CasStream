from flask import current_app
from flask.cli import with_appcontext
import click

from app import db
from app.models import PrizeTemplate, GameConfig


PRIZE_TITLES = [
    "Сказать привет",
    "Присесть 10 раз",
    "Сделать сигну",
    "Выпить чай",
    "Спеть песенку",
]


def register_commands(app):
    from app.services.tree_catalog import tree_offer, tree_rewards

    from app.services.winter_reliability import tree_check, tree_repair, tree_watch

    app.cli.add_command(tree_watch)
    app.cli.add_command(tree_check)
    app.cli.add_command(tree_repair)
    app.cli.add_command(tree_offer)
    app.cli.add_command(tree_rewards)

    @app.cli.command("seed")
    @with_appcontext
    def seed():
        created_templates = 0
        for title in PRIZE_TITLES:
            existing = PrizeTemplate.query.filter_by(title=title).first()
            if existing is None:
                db.session.add(PrizeTemplate(title=title))
                created_templates += 1

        from app.services.slots_service import DEFAULT_PAYOUTS, DEFAULT_SYMBOLS, DEFAULT_WIN_CHANCE

        slots_cfg = GameConfig.query.filter_by(game_key="slots").first()
        slots_defaults = {
            "symbols": [dict(s) for s in DEFAULT_SYMBOLS],
            "payouts": dict(DEFAULT_PAYOUTS),
            "win_chance": DEFAULT_WIN_CHANCE,
        }
        if slots_cfg is None:
            db.session.add(GameConfig(
                game_key="slots",
                is_enabled=True,
                min_bet=10,
                max_bet=1000,
                config_json=dict(slots_defaults),
            ))
        else:
            config = dict(slots_cfg.config_json or {})
            if "symbols" not in config or not config.get("symbols"):
                config["symbols"] = list(slots_defaults["symbols"])
            elif isinstance(config["symbols"][0], str):
                config["symbols"] = [
                    {"symbol": s, "weight": slots_defaults["symbols"][min(i, len(slots_defaults["symbols"]) - 1)]["weight"]}
                    for i, s in enumerate(config["symbols"])
                ]
            if "payouts" not in config or not config.get("payouts"):
                config["payouts"] = dict(slots_defaults["payouts"])
            if "win_chance" not in config:
                config["win_chance"] = slots_defaults["win_chance"]
            slots_cfg.config_json = config

        bj_cfg = GameConfig.query.filter_by(game_key="blackjack").first()
        if bj_cfg is None:
            db.session.add(GameConfig(
                game_key="blackjack",
                is_enabled=True,
                min_bet=10,
                max_bet=1000,
                config_json={"decks": 6, "blackjack_payout": 1.5},
            ))

        db.session.commit()
        click.echo("Seed completed.")

    @app.cli.command("twitch-sync")
    @with_appcontext
    def twitch_sync():
        from app.workers.twitch_worker import run_worker_cycle

        result = run_worker_cycle(current_app)
        click.echo(f"Twitch sync finished: {result}")
        if result["failures"]:
            raise click.ClickException("Worker cycle incomplete")

    @app.cli.command("worker-health")
    @with_appcontext
    def worker_health():
        from app.operations import worker_ready
        if not worker_ready(current_app):
            raise click.ClickException("Worker heartbeat stale or missing")

    @app.cli.command("twitch-worker")
    @with_appcontext
    def twitch_worker():
        import signal
        import threading
        from app.workers.twitch_worker import start_twitch_worker

        stop_event = threading.Event()

        def _handle_stop(signum, frame):
            stop_event.set()

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_stop)
        prev_sigint = signal.signal(signal.SIGINT, _handle_stop)

        thread, _ = start_twitch_worker(current_app._get_current_object(), stop_event=stop_event)
        click.echo("Twitch background worker started. Press Ctrl+C or send SIGTERM to stop.")
        try:
            while thread.is_alive() and not stop_event.is_set():
                thread.join(timeout=1.0)
        except KeyboardInterrupt:
            stop_event.set()
        finally:
            stop_event.set()
            thread.join(timeout=15.0)
            signal.signal(signal.SIGTERM, prev_sigterm)
            signal.signal(signal.SIGINT, prev_sigint)
            click.echo("Twitch background worker stopped.")

    @app.cli.command("twitch-subscribe")
    @click.argument("slug")
    @with_appcontext
    def twitch_subscribe(slug):
        from app.models import Streamer
        from app.services.twitch_service import create_eventsub_subscription

        streamer = Streamer.query.filter_by(slug=slug, is_active=True).first()
        if streamer is None:
            raise click.ClickException(f"Стример '{slug}' не найден или неактивен")
        result = create_eventsub_subscription(streamer)
        click.echo(f"EventSub subscription result: {result}")

    @app.cli.command("seed-dev")
    @with_appcontext
    def seed_dev():
        from app.models import Streamer, Wallet
        from app.services.auth_service import authenticate_dev, ensure_dev_moderator_assignment
        from app.services.economy_service import change_balance

        viewer = authenticate_dev("viewer")
        s2 = authenticate_dev("streamer2")
        s3 = authenticate_dev("streamer3")
        mod_user = authenticate_dev("mod")
        if mod_user is not None:
            ensure_dev_moderator_assignment(mod_user)
        for u in (s2, s3):
            st = Streamer.query.filter_by(user_id=u.id).first()
            if st is not None:
                wallet = Wallet.query.filter_by(user_id=viewer.id, streamer_id=st.id).first()
                if wallet is None or wallet.balance == 0:
                    change_balance(viewer.id, st.id, 1000, "manual_adjust", reason="Dev seed")
        click.echo("Dev streamers seeded (neonfox, cyberwolf) and dev_mod assigned to neonfox.")

    @app.cli.command("set-admin")
    @click.argument("username")
    @click.option("--revoke", is_flag=True, help="Снять права глобального администратора")
    @with_appcontext
    def set_admin(username, revoke):
        from sqlalchemy import func, or_
        from app.models import AuditLog, User

        login = (username or "").strip().lstrip("@")
        if not login:
            raise click.ClickException("Укажите username или twitch_id пользователя")

        matches = User.query.filter(
            or_(
                func.lower(User.username) == login.lower(),
                func.lower(User.twitch_id) == login.lower(),
            )
        ).all()
        user = None
        if len(matches) == 1:
            user = matches[0]
        elif matches:
            user = next((u for u in matches if u.twitch_id is not None), matches[0])
        if user is None:
            raise click.ClickException(
                f"Пользователь '{login}' не найден. Сначала он должен один раз войти на платформу через Twitch."
            )

        new_role = "user" if revoke else "admin"
        user.global_role = new_role
        if revoke:
            user.session_version = (user.session_version or 1) + 1
        db.session.add(
            AuditLog(
                actor_id=None,
                action="cli_admin_role_updated",
                details_json={
                    "user_id": user.id,
                    "username": user.username,
                    "global_role": new_role,
                },
            )
        )
        db.session.commit()
        if revoke:
            click.echo(f"Права администратора сняты с пользователя @{user.username} (id={user.id}).")
        else:
            click.echo(f"Пользователь @{user.username} (id={user.id}) назначен глобальным администратором.")

    @app.cli.command("create-admin")
    @click.argument("username")
    @click.option("--password", default=None, help="Пароль (минимум 12 символов)")
    @click.option("--display-name", default=None, help="Отображаемое имя")
    @click.option("--generate", is_flag=True, help="Сгенерировать случайный надёжный пароль")
    @with_appcontext
    def create_admin(username, password, display_name, generate):
        import secrets
        from app.services.auth_service import create_or_update_local_admin

        generated_pw = None
        if generate:
            generated_pw = secrets.token_urlsafe(18)
            password = generated_pw
        elif not password:
            password = click.prompt("Пароль (мин. 12 символов)", hide_input=True, confirmation_prompt=True)

        try:
            user, created = create_or_update_local_admin(username, password, display_name=display_name)
        except ValueError as exc:
            raise click.ClickException(str(exc))

        action_word = "создан" if created else "обновлён"
        click.echo(f"Локальный администратор @{user.username} (id={user.id}) {action_word}.")
        if generated_pw:
            click.echo(f"Сгенерированный пароль: {generated_pw}")
