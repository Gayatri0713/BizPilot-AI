
import os
import sqlite3
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

# Project paths
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "app" / "bizpilot.db"

# Load existing environment variables
load_dotenv(BASE_DIR / ".env")
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")


def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def get_table_columns(connection, table):
    return {
        row["name"]
        for row in connection.execute(
            f"PRAGMA table_info({table})"
        ).fetchall()
    }


def get_project(project_id):
    with get_connection() as connection:
        return connection.execute(
            "SELECT * FROM projects WHERE id = ?",
            (project_id,)
        ).fetchone()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = (
        "Welcome to BizPilot AI! 🤖\n\n"
        "You can manage and monitor your project information here.\n\n"
        "/projects - View all projects\n"
        "/project ID - View project details\n"
        "/vendors ID - View discovered vendors\n"
        "/quotes ID - View vendor quotations\n"
        "/tasks ID - View project tasks\n"
        "/help - Show commands\n\n"
        "Example: /project 1"
    )
    await update.message.reply_text(message)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await start(update, context)


async def projects(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, project_name, budget, status FROM projects ORDER BY id"
        ).fetchall()

    if not rows:
        await update.message.reply_text("No projects found.")
        return

    message = "📁 YOUR BIZPILOT PROJECTS\n\n"

    for row in rows:
        message += (
            f"Project ID: {row['id']}\n"
            f"Name: {row['project_name']}\n"
            f"Budget: ₹{row['budget']:,.2f}\n"
            f"Status: {row['status']}\n\n"
        )

    await update.message.reply_text(message)


async def project(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Please provide a project ID.\nExample: /project 1"
        )
        return

    try:
        project_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Project ID must be a number.")
        return

    with get_connection() as connection:
        row = get_project(project_id)

        if not row:
            await update.message.reply_text("Project not found.")
            return

        columns = get_table_columns(connection, "projects")

        message = (
            f"📊 PROJECT DETAILS\n\n"
            f"ID: {row['id']}\n"
            f"Name: {row['project_name']}\n"
            f"Requirements: {row['requirement']}\n"
            f"Budget: ₹{row['budget']:,.2f}\n"
            f"Status: {row['status']}\n"
        )

        if "location" in columns:
            message += f"Location: {row['location'] or 'Not specified'}\n"

        quotation_count = connection.execute(
            "SELECT COUNT(*) FROM quotations WHERE project_id = ?",
            (project_id,)
        ).fetchone()[0]

        vendor_count = connection.execute(
            "SELECT COUNT(*) FROM vendors WHERE project_id = ?",
            (project_id,)
        ).fetchone()[0]

        task_count = connection.execute(
            "SELECT COUNT(*) FROM tasks WHERE project_id = ?",
            (project_id,)
        ).fetchone()[0]

        message += (
            f"\nDiscovered vendors: {vendor_count}\n"
            f"Saved quotations: {quotation_count}\n"
            f"Total tasks: {task_count}"
        )

    await update.message.reply_text(message)


async def vendors(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /vendors 1")
        return

    try:
        project_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Project ID must be a number.")
        return

    with get_connection() as connection:
        rows = connection.execute(
            "SELECT name, category, address, phone "
            "FROM vendors WHERE project_id = ?",
            (project_id,)
        ).fetchall()

    if not rows:
        await update.message.reply_text("No discovered vendors for this project.")
        return

    message = f"🏢 DISCOVERED VENDORS - PROJECT {project_id}\n\n"

    for row in rows:
        message += (
            f"Name: {row['name']}\n"
            f"Category: {row['category'] or 'Not specified'}\n"
            f"Address: {row['address'] or 'Not available'}\n"
            f"Phone: {row['phone'] or 'Not available'}\n\n"
        )

    await update.message.reply_text(message[:4000])


async def quotes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /quotes 1")
        return

    try:
        project_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Project ID must be a number.")
        return

    with get_connection() as connection:
        rows = connection.execute(
            "SELECT vendor_name, category, quoted_price, delivery_days, "
            "payment_terms FROM quotations WHERE project_id = ?",
            (project_id,)
        ).fetchall()

    if not rows:
        await update.message.reply_text("No quotations saved for this project.")
        return

    message = f"💰 VENDOR QUOTATIONS - PROJECT {project_id}\n\n"

    for row in rows:
        message += (
            f"Vendor: {row['vendor_name']}\n"
            f"Category: {row['category']}\n"
            f"Price: ₹{row['quoted_price']:,.2f}\n"
            f"Delivery: {row['delivery_days']} days\n"
            f"Payment: {row['payment_terms'] or 'Not specified'}\n\n"
        )

    await update.message.reply_text(message[:4000])


async def tasks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /tasks 1")
        return

    try:
        project_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Project ID must be a number.")
        return

    with get_connection() as connection:
        rows = connection.execute(
            "SELECT task_name, status, due_date, estimated_cost "
            "FROM tasks WHERE project_id = ?",
            (project_id,)
        ).fetchall()

    if not rows:
        await update.message.reply_text("No tasks found for this project.")
        return

    completed = sum(1 for row in rows if row["status"] == "Completed")
    progress = completed / len(rows) * 100

    message = (
        f"📋 PROJECT TASKS - {project_id}\n\n"
        f"Total tasks: {len(rows)}\n"
        f"Completed: {completed}\n"
        f"Overall progress: {progress:.1f}%\n\n"
    )

    for row in rows:
        message += (
            f"Task: {row['task_name']}\n"
            f"Status: {row['status']}\n"
            f"Due date: {row['due_date']}\n"
            f"Estimated cost: ₹{row['estimated_cost']:,.2f}\n\n"
        )

    await update.message.reply_text(message[:4000])


def main():
    if not BOT_TOKEN:
        print("ERROR: TELEGRAM_BOT_TOKEN is missing from .env")
        return

    if not DB_PATH.exists():
        print(f"ERROR: Database not found: {DB_PATH}")
        return

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("projects", projects))
    app.add_handler(CommandHandler("project", project))
    app.add_handler(CommandHandler("vendors", vendors))
    app.add_handler(CommandHandler("quotes", quotes))
    app.add_handler(CommandHandler("tasks", tasks))

    print("BizPilot AI Telegram bot is running!")
    app.run_polling()


if __name__ == "__main__":
    main()
