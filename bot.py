import discord
from discord.ext import commands
import os
import re
import io
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from scraper import fetch_metadata, extract_video_cover

LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)

def log_metadata(url: str, metadata: dict):
    # Extract post ID from URL (last path segment, strip query string)
    post_id = url.rstrip('/').split('/')[-1].split('?')[0] or "unknown"
    platform = "instagram" if "instagram.com" in url else "threads"
    path = os.path.join(LOG_DIR, platform, f"{post_id}.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tz_tpe = timezone(timedelta(hours=8))
    ts = datetime.now(tz_tpe).strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"URL: {url}",
        f"Fetched: {ts}",
        f"Title: {metadata.get('title')}",
        f"Description: {metadata.get('description')}",
        f"Image: {metadata.get('image')}",
        f"Video: {metadata.get('video')}",
        f"Type: {metadata.get('type')}",
        f"Card: {metadata.get('card')}",
        f"Taken At: {metadata.get('taken_at')}",
    ]
    images = metadata.get("images", [])
    if images:
        lines.append(f"Carousel Images ({len(images)}):")
        for i, img in enumerate(images, 1):
            lines.append(f"  [{i}] {img}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

# Load environment variables
load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')

# Bot setup
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# Regex to match threads.com/.net or instagram.com URLs (excluding stories)
META_URL_PATTERN = re.compile(r'https?://(?:www\.)?(?:threads\.(?:com|net)/(?:t/|@[a-zA-Z0-9._-]+/post/|share/)|instagram\.com/(?:p|reel|tv)/)[a-zA-Z0-9_-]+')

@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f'Logged in as {bot.user.name} (ID: {bot.user.id})')
    print('------')



# Anything Discord may turn into an emoji. Deliberately broad: a plain symbol
# caught by mistake is merely left out of the link.
EMOJI_PATTERN = re.compile(
    '((?:[0-9#*]\ufe0f?\u20e3|[\u00a9\u00ae\u200d\u203c\u2049\u2122\u2139\u2190-\u21ff\u2300-\u27bf'
    '\u2900-\u297f\u2b00-\u2bff\u3030\u303d\u3297\u3299\ufe0f\U0001f000-\U0001faff\U000e0020-\U000e007f])+)'
)

def link_title(title: str, url: str):
    """Bold, linked title for a text display. Discord shows a masked link as raw
    text when its label contains an emoji, so link only the text around them."""
    out = []
    for i, part in enumerate(EMOJI_PATTERN.split(" ".join(title.split()))):
        text = part.strip()
        if i % 2 or not text:  # odd entries are the emoji themselves
            out.append(part)
            continue
        label = re.sub(r'([\\*_~`|\[\]])', r'\\\1', text)
        out.append(part.replace(text, f"[{label}]({url})", 1))
    return f"**{''.join(out)}**"

def build_video_view(metadata: dict, title: str, description: str, platform_name: str, color: int):
    """Card for video posts. Bots can't set an embed's video, but a Components
    V2 media gallery plays one from its direct URL, with nothing to upload."""
    header = link_title(title, metadata.get("url"))
    footer = f"-# {platform_name}"
    if metadata.get("taken_at"):
        footer += f" • <t:{int(metadata['taken_at'])}:f>"

    # All text in one message may total at most 4000 characters
    room = 4000 - len(header) - len(footer) - 1  # newline after the header
    if len(description) > room:
        description = description[:room - 3] + "..."

    gallery = discord.ui.MediaGallery(
        *(discord.MediaGalleryItem(u) for u in [metadata["video"], *metadata.get("images", [])][:10])
    )
    # Header and caption share one text display: separate ones get a wider gap
    # than an embed has between its title and description.
    items = [discord.ui.TextDisplay(f"{header}\n{description}".strip()), gallery, discord.ui.TextDisplay(footer)]

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*items, accent_colour=color))
    return view

# Track original messages and bot responses
# Key: Original Message ID, Value: Bot Response Message ID
response_map = {}

@bot.event
async def on_message(message):
    # Ignore bot's own messages
    if message.author == bot.user:
        return

    # General log for received message (optional, but requested for visibility)
    # print(f"Received message from {message.author}: {message.content[:50]}...")


    # Remove spoiler content before finding URLs
    # Discord spoilers are enclosed in ||...||
    content_without_spoilers = re.sub(r'\|\|.*?\|\|', '', message.content, flags=re.DOTALL)

    # Find URLs in the non-spoiler content
    urls = META_URL_PATTERN.findall(content_without_spoilers)

    for url in urls:

        # Clean URL (remove query parameters like ?xmt=...)
        clean_url = url.split('?')[0]
        server_name = message.guild.name if message.guild else "Direct Message"
        channel_name = message.channel.name if hasattr(message.channel, 'name') else "DM Channel"
        tz_tpe = timezone(timedelta(hours=8))
        timestamp = datetime.now(tz_tpe).strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{timestamp}] {clean_url} from {server_name} / {channel_name}", flush=True)
        metadata = await fetch_metadata(clean_url)
        
        if metadata:
            log_metadata(clean_url, metadata)
            # Create Embed
            description = metadata.get("description") or ""
            raw_title = metadata.get("title") or "Meta Post"

            # Determine Platform for Footer and Color
            platform_name = "Instagram" if "instagram.com" in clean_url else "Threads"
            platform_icon = "https://cdn-icons-png.flaticon.com/128/2111/2111463.png" if platform_name == "Instagram" else "https://cdn-icons-png.flaticon.com/128/12105/12105338.png"
            embed_color = 0xC13584 if platform_name == "Instagram" else 0x000000

            if platform_name == "Instagram":
                # IG: Extract Name from "Name on Instagram:..." (or localized "Name在 Instagram:...")
                title_sep = re.search(r'(?:\bon\b\s*|在\s*)Instagram', raw_title)
                name = raw_title[:title_sep.start()] if title_sep else raw_title

                # IG: Extract username and clean description from "likes - username on Date: \"...\"."
                # (or localized "likes - username 於 Date: \"...\".")
                username = ""
                clean_desc = description
                desc_sep = re.search(r'\s(?:on|於)\s', description)
                if desc_sep and ": \"" in description:
                    prefix = description.split(": \"", 1)[0]
                    username_part = prefix[:desc_sep.start()]
                    if " - " in username_part:
                        username = username_part.split(" - ")[-1].strip()
                    else:
                        username = username_part.strip()

                    clean_desc = description.split(": \"", 1)[1]
                    
                    # Strip whitespace first to handle cases like '". '
                    clean_desc = clean_desc.strip()
                    # IG sometimes prepends a lone "." before the actual content
                    if clean_desc.startswith(".\n"):
                        clean_desc = clean_desc[2:].strip()
                    if clean_desc.endswith("\"."):
                        clean_desc = clean_desc[:-2]
                    elif clean_desc.endswith("\""):
                        clean_desc = clean_desc[:-1]
                
                embed_title = f"{name} ({username})" if username else name
                description = clean_desc
                
                # IG 150 char limit
                if len(description) > 150:
                    description = description[:150] + "..."
            else:
                # Threads: no length limit
                embed_title = raw_title

            response = None
            if metadata.get("video"):
                try:
                    view = build_video_view(metadata, embed_title, description, platform_name, embed_color)
                    # Unlike embeds, text displays do ping, so a caption
                    # containing @everyone must not be allowed to.
                    response = await message.reply(
                        view=view, silent=True, allowed_mentions=discord.AllowedMentions.none()
                    )
                except discord.HTTPException as e:
                    print(f"Failed to send video card for {clean_url}, falling back to embed: {e}", flush=True)
                    if metadata.get("needs_cover"):
                        metadata["cover_bytes"] = await extract_video_cover(metadata["video"])

            if response is None:
                embed = discord.Embed(
                    title=embed_title,
                    description=description,
                    url=metadata.get("url"),
                    color=embed_color
                )
            
                # A cover frame we decoded ourselves has no public URL, so it must
                # be uploaded with the message and referenced via attachment://
                cover_bytes = metadata.get("cover_bytes")
                files = []
                if cover_bytes:
                    files.append(discord.File(io.BytesIO(cover_bytes), filename="cover.jpg"))
                    embed.set_image(url="attachment://cover.jpg")
                elif metadata.get("image"):
                    # Use large image for posts with media, small thumbnail for text-only/profile posts
                    if metadata.get("card") == "summary_large_image" or metadata.get("video"):
                        embed.set_image(url=metadata["image"])
                    else:
                        embed.set_thumbnail(url=metadata["image"])
            
                if metadata.get("taken_at"):
                    # Discord embed timestamp expects a UTC datetime object
                    embed.timestamp = datetime.fromtimestamp(metadata["taken_at"], tz=timezone.utc)

                embed.set_footer(
                    text=platform_name, 
                    icon_url=platform_icon
                )

                # Build gallery embeds for multi-image posts
                images = metadata.get("images", [])
                if images:
                    embed.set_image(url=images[0])
                if len(images) > 1:
                    # Gallery mode: multiple embeds sharing the same url renders as a grid
                    post_url = metadata.get("url")
                    extra_embeds = [
                        discord.Embed(url=post_url).set_image(url=img)
                        for img in images[1:]
                    ]
                    response = await message.reply(embeds=[embed] + extra_embeds, files=files, mention_author=False, silent=True)
                else:
                    response = await message.reply(embed=embed, files=files, mention_author=False, silent=True)

            response_map[message.id] = response.id

            # Hide Discord's built-in link preview after our custom preview is sent.
            # This only suppresses embeds on the user's original message; it does
            # not delete the message or its URL. The bot may not have permission
            # to manage messages, so failure here must never stop the bot.
            try:
                await message.edit(suppress=True)
            except Exception as e:
                print(f"Failed to suppress original link preview for message {message.id}: {e}", flush=True)

            # Keep map size in check (limit to last 1000 messages)
            if len(response_map) > 1000:
                oldest_key = next(iter(response_map))
                del response_map[oldest_key]
    
    # Process other commands if any
    await bot.process_commands(message)

@bot.event
async def on_raw_message_delete(payload):
    # Check if the deleted message was one we responded to
    if payload.message_id in response_map:
        bot_msg_id = response_map.pop(payload.message_id)
        channel = bot.get_channel(payload.channel_id)
        if channel:
            try:
                bot_msg = await channel.fetch_message(bot_msg_id)
                await bot_msg.delete()
                server_name = channel.guild.name if hasattr(channel, 'guild') and channel.guild else "Direct Message"
                channel_name = channel.name if hasattr(channel, 'name') else "DM Channel"
                tz_tpe = timezone(timedelta(hours=8))
                timestamp = datetime.now(tz_tpe).strftime("%Y-%m-%d %H:%M:%S")
                print(f"[{timestamp}] Deleted bot response for original message {payload.message_id} from {server_name} / {channel_name}", flush=True)
            except Exception as e:
                print(f"Failed to delete bot message: {e}")

if __name__ == "__main__":
    if not TOKEN or TOKEN == "your_bot_token_here":
        print("Error: DISCORD_TOKEN is not set in .env file.")
    else:
        bot.run(TOKEN)
