import asyncio
import discord
import json
import logging
import os
import random
import subprocess
import sys
import time
import nacl
from discord.ext import commands
import yt_dlp as youtube_dl
from src.discord_helpers import typing_indicator

log = logging.getLogger(__name__)

# YouTube's stream links expire after about 6 hours, so a saved lookup is only
# reused while it's younger than this. Older ones are looked up again.
LOOKUP_MAX_AGE = 5 * 60 * 60

# CP3 leaves a voice channel once it has had no people in it (bots don't count) for this long.
ALONE_TIMEOUT = 5 * 60


class YTDLPOpusAudio(discord.FFmpegOpusAudio):
    """Plays audio that a yt-dlp subprocess downloads and pipes into ffmpeg.

    YouTube refuses to hand its audio links to ffmpeg directly, so yt-dlp does the
    downloading. When the song ends or is skipped, the yt-dlp process is stopped too.
    """

    def __init__(self, process, **kwargs):
        self.ytdlp_process = process
        super().__init__(process.stdout, pipe=True, **kwargs)

    def cleanup(self):
        super().cleanup()
        try:
            self.ytdlp_process.kill()
        except Exception:
            pass


class Music(commands.Cog):
    def __init__(self, client):
        self.client = client
        self.queue = {}
        self.is_playing = {}
        self.leave_when_done = set()  # servers where CP3 should leave after the last song ($crisis)
        self.alone_timers = {}  # server id -> countdown that makes CP3 leave if its channel stays empty
        self.FFMPEG_OPTIONS = {
            "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
            "options": "-vn"
        }
        self.YDL_OPTIONS = {
            "format": "bestaudio/best[protocol^=m3u8]/best",
            "quiet": True
        }
        if os.environ.get("YTDLP_COOKIES"):
            self.YDL_OPTIONS["cookiefile"] = os.environ["YTDLP_COOKIES"]
        self.title = {}
        self.channel = {}
        self.duration = {}
        self.thumbnail = {}

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        client = "{0.user}".format(self.client)
        if str(member) == client:
            if after.channel is None:
                if member.guild.id in self.is_playing:
                    del self.is_playing[member.guild.id]

                if member.guild.id in self.queue:
                    del self.queue[member.guild.id]

                if member.guild.id in self.title:
                    del self.title[member.guild.id]

                if member.guild.id in self.channel:
                    del self.channel[member.guild.id]

                if member.guild.id in self.duration:
                    del self.duration[member.guild.id]

                if member.guild.id in self.thumbnail:
                    del self.thumbnail[member.guild.id]

                self.leave_when_done.discard(member.guild.id)

        # Anyone joining, leaving or moving can change whether CP3 is alone, so check every time.
        self.check_alone(member.guild)

    def check_alone(self, guild):
        """Starts a countdown when CP3's voice channel has no people in it, and cancels it when someone is back."""
        vc = guild.voice_client
        timer = self.alone_timers.get(guild.id)
        if vc is not None and vc.channel is not None and not self.people_in(vc.channel):
            if timer is None or timer.done():
                self.alone_timers[guild.id] = asyncio.create_task(self.leave_if_still_alone(guild))
        elif timer is not None:
            timer.cancel()
            del self.alone_timers[guild.id]

    def people_in(self, channel):
        return [m for m in channel.members if not m.bot]

    async def leave_if_still_alone(self, guild):
        await asyncio.sleep(ALONE_TIMEOUT)
        self.alone_timers.pop(guild.id, None)
        vc = guild.voice_client
        # Double-check: someone may have joined right at the end of the countdown.
        if vc is not None and vc.channel is not None and not self.people_in(vc.channel):
            log.info("Leaving voice in guild %s: nobody there for %s seconds", guild.id, ALONE_TIMEOUT)
            await vc.disconnect()

    def has_star(self, title):
        if "*" in title:
            return title
        return "***" + title + "***"

    @commands.command()
    @commands.bot_has_permissions(send_messages=True)
    async def join(self, ctx):
        if ctx.author.voice is None:
            await ctx.send("**You're not in a voice channel.**")
        else:
            voice_channel = ctx.author.voice.channel
            bot_perms = voice_channel.permissions_for(ctx.guild.me)

            if bot_perms.view_channel == True and bot_perms.connect == True and bot_perms.speak == True:
                if ctx.voice_client is None or ctx.voice_client.channel != voice_channel:
                    self.is_playing[ctx.guild.id] = False
                    if ctx.voice_client is None:
                        self.queue[ctx.guild.id] = []
                        await voice_channel.connect()
                    else:
                        self.queue[ctx.guild.id].clear()
                        await ctx.voice_client.move_to(voice_channel)
                else:
                    await ctx.send("**Already in the voice channel.**")
            else:
                await ctx.send(
                    "**Make sure that CP3 can view the channel, connect to the channel, and speak in the channel!**")

    @commands.command(aliases=["disconnect", "dc"])
    @commands.bot_has_permissions(send_messages=True)
    async def leave(self, ctx):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.voice_client is not None:
            if is_admin == True or ctx.author.voice is not None:
                if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                    await ctx.voice_client.disconnect()
                else:
                    await ctx.send("**Can't disconnect the bot unless you're in the same channel.**")
            else:
                await ctx.send("**Can't disconnect the bot unless you're in the same channel.**")
        else:
            await ctx.send("**Already not in voice channel.**")

    @commands.command(aliases=["add"])
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def play(self, ctx, *url):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.voice_client is not None:
            if is_admin == True or ctx.author.voice is not None:
                if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                    try:
                        async with typing_indicator(ctx):  # "CP3 is typing..." while we search YouTube
                            info = await asyncio.to_thread(self.lookup, url)  # the bot keeps running meanwhile
                        fetched_at = time.time()

                        # The bot may have been disconnected (or moved) during the lookup.
                        vc = ctx.voice_client
                        if vc is None or not vc.is_connected():
                            await ctx.send("**CP3 left the voice channel before the song could start.**")
                            return

                        url2 = info["url"]
                        title_url = str(info.get('webpage_url', None))
                        temp_title = str(info.get('title', None))
                        title = f"[{temp_title}]({title_url})"
                        channel = str(info.get('channel', None))
                        duration = info.get('duration', None)
                        thumbnail = str(info.get('thumbnail', None))
                        mins = str(duration // 60)
                        seconds = str(duration % 60)

                        if len(seconds) < 2:
                            seconds = "0" + seconds

                        duration = mins + ":" + seconds

                        if self.is_playing[ctx.guild.id] == True:
                            self.queue[ctx.guild.id].append([title_url, title, channel, duration, thumbnail, info, fetched_at])
                            embed = discord.Embed(title="**Song added:**", description=self.has_star(title),
                                                  color=0x4B0082)
                            embed.add_field(name="**Channel:**", value="***" + channel + "***", inline=True)
                            embed.add_field(name="**Duration:**", value="***" + duration + "***", inline=True)
                            embed.add_field(name="**Queue Position:**",
                                            value="***" + str(len(self.queue[ctx.guild.id])) + "***", inline=True)
                            embed.set_thumbnail(url=thumbnail)
                            await ctx.send(embed=embed)
                        else:
                            self.is_playing[ctx.guild.id] = True
                            self.title[ctx.guild.id] = title
                            self.channel[ctx.guild.id] = channel
                            self.duration[ctx.guild.id] = duration
                            self.thumbnail[ctx.guild.id] = thumbnail
                            source = self.ytdlp_source(title_url, info, fetched_at)
                            vc.play(source, after=lambda e: self.play_next(ctx))
                            await ctx.invoke(self.client.get_command("current"))
                    except Exception:
                        log.exception("$play failed for %r", url)
                        await ctx.send("**Either link is not valid, or video was not located.**")
                else:
                    await ctx.send("**Can't play a video if you're not in the same channel.**")
            else:
                await ctx.send("**Can't play a video if you're not in the same channel.**")
        else:
            await ctx.send("**Not in a channel - can't play a video.**")

    def lookup(self, url):
        """Asks YouTube about the song. Blocking, so $play runs it in a background thread."""
        with youtube_dl.YoutubeDL(self.YDL_OPTIONS) as ydl:
            # print("Searching YouTube for:", f"ytsearch:{url}")
            if len(url) == 1 and ("/" in url[0] or "." in url[0]):
                info = ydl.extract_info(url[0], download=False)
            elif len(url) == 1:
                # A single word with no "/" or "." is a search term, not a link.
                info = ydl.extract_info(f"ytsearch:{url[0]}", download=False)['entries'][0]
            else:
                info = ydl.extract_info("ytsearch:" + " ".join(url), download=False)['entries'][0]
            info = ydl.sanitize_info(info)  # plain JSON data, so the download process can reuse it
        for key in ("automatic_captions", "subtitles", "heatmap"):
            info.pop(key, None)  # big and unused: ~590 KB down to ~80 KB per song
        return info

    def ytdlp_source(self, page_url, info=None, fetched_at=None):
        command = [sys.executable, "-m", "yt_dlp", "-f", self.YDL_OPTIONS["format"], "-o", "-", "--quiet",
                   "--no-warnings", "--no-playlist"]
        if self.YDL_OPTIONS.get("cookiefile"):
            command += ["--cookies", self.YDL_OPTIONS["cookiefile"]]

        if info is not None and time.time() - fetched_at < LOOKUP_MAX_AGE:
            # Reuse $play's lookup ("-" = read it from stdin), so this process skips
            # straight to downloading instead of asking YouTube about the song again.
            command += ["--load-info-json", "-"]
        else:
            command.append(page_url)  # no saved lookup, or its links may have expired
            info = None

        process = subprocess.Popen(command, stdin=subprocess.PIPE if info else None,
                                   stdout=subprocess.PIPE, stderr=None)
        if info:
            process.stdin.write(json.dumps(info).encode())
            process.stdin.close()
        return YTDLPOpusAudio(process, options="-vn")

    def play_next(self, ctx):
        if ctx.guild.id not in self.queue:
            return  # bot was disconnected; on_voice_state_update already cleaned up this server
        if len(self.queue[ctx.guild.id]) > 0:
            # Something was queued after $crisis, so this is a normal music session now: don't auto-leave.
            self.leave_when_done.discard(ctx.guild.id)
            vc = ctx.voice_client
            queue = self.queue[ctx.guild.id]
            url = queue[0][0]
            info, fetched_at = queue[0][5], queue[0][6]
            self.title[ctx.guild.id] = queue[0][1]
            self.channel[ctx.guild.id] = queue[0][2]
            self.duration[ctx.guild.id] = queue[0][3]
            self.thumbnail[ctx.guild.id] = queue[0][4]
            self.queue[ctx.guild.id].pop(0)
            vc.play(self.ytdlp_source(url, info, fetched_at), after=lambda e: self.play_next(ctx))
        else:
            self.is_playing[ctx.guild.id] = False
            if ctx.guild.id in self.leave_when_done and ctx.voice_client is not None:
                # This runs on the audio thread, so hand the disconnect to the bot's event loop.
                asyncio.run_coroutine_threadsafe(ctx.voice_client.disconnect(), self.client.loop)

    @commands.command(aliases=["next"])
    @commands.bot_has_permissions(send_messages=True)
    async def skip(self, ctx):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.guild.id in self.is_playing:
            if self.is_playing[ctx.guild.id] == True:
                if is_admin == True or ctx.author.voice is not None:
                    if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                        ctx.voice_client.stop()
                        await ctx.send("**Song has been skipped.**")
                    else:
                        await ctx.send("**Can't skip a song if you're not in the same voice channel.**")
                else:
                    await ctx.send("**Can't skip a song if you're not in the same voice channel.**")
            else:
                await ctx.send("**No songs in queue.**")
        else:
            await ctx.send("**Not in a voice chat - nothing to skip.**")

    @commands.command(aliases=["now", "np", "playing"])
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def current(self, ctx):
        if ctx.guild.id in self.is_playing:
            if self.is_playing[ctx.guild.id] == True:
                embed = discord.Embed(title="**Current Song:**", description=self.has_star(self.title[ctx.guild.id]),
                                      color=0x8B0000)
                embed.add_field(name="**Channel:**", value="***" + self.channel[ctx.guild.id] + "***", inline=True)
                embed.add_field(name="**Duration:**", value="***" + self.duration[ctx.guild.id] + "***", inline=True)
                embed.set_thumbnail(url=self.thumbnail[ctx.guild.id])
                await ctx.send(embed=embed)
            else:
                await ctx.send("**No song is being played currently.**")
        else:
            await ctx.send("**Not in a voice chat - nothing is being played currently.**")

    @commands.command(aliases=["stop"])
    @commands.bot_has_permissions(send_messages=True)
    async def pause(self, ctx):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.guild.id in self.is_playing:
            if self.is_playing[ctx.guild.id] == True:
                if is_admin == True or ctx.author.voice is not None:
                    if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                        if ctx.voice_client.is_paused():
                            await ctx.send("**Song is already paused.**")
                        else:
                            ctx.voice_client.pause()
                            await ctx.send("**CP3 has stopped playing.**")
                    else:
                        await ctx.send("**Can't pause the song if you're not in the same voice channel.**")
                else:
                    await ctx.send("**Can't pause the song if you're not in the same voice channel.**")
            else:
                await ctx.send("**No song to pause.**")
        else:
            await ctx.send("**Not in a voice chat - no song to pause.**")

    @commands.command(aliases=["start"])
    @commands.bot_has_permissions(send_messages=True)
    async def resume(self, ctx):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.guild.id in self.is_playing:
            if self.is_playing[ctx.guild.id] == True:
                if is_admin == True or ctx.author.voice is not None:
                    if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                        if ctx.voice_client.is_paused():
                            ctx.voice_client.resume()
                            await ctx.send("**CP3 has resumed playing.**")
                        else:
                            await ctx.send("**Song is already being played.**")
                    else:
                        await ctx.send("**Can't resume the song if you're not in the same voice channel.**")
                else:
                    await ctx.send("**Can't resume the song if you're not in the same voice channel.**")
            else:
                await ctx.send("**No song to resume.**")
        else:
            await ctx.send("**Not in a voice chat - no song to resume.**")

    @commands.command(aliases=["q"])
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def queue(self, ctx):
        if ctx.guild.id in self.is_playing:
            if self.queue[ctx.guild.id] != []:
                embed_template = discord.Embed(title="**Queue:**", description="", color=0x670A0A)
                embeds = [embed_template]
                embed_index = 0

                for i in range(len(self.queue[ctx.guild.id])):
                    if "*" in str(self.queue[ctx.guild.id][i][1]):
                        str1 = str(i + 1) + ". " + str(self.queue[ctx.guild.id][i][1]) + " ***| `" + \
                               self.queue[ctx.guild.id][i][3] + "`***\n\n"
                    else:
                        str1 = "***" + str(i + 1) + ". " + str(self.queue[ctx.guild.id][i][1]) + " | `" + \
                               self.queue[ctx.guild.id][i][3] + "`***\n\n"

                    if len(embeds[embed_index].description) + len(str1) > 4096:
                        embeds.append(discord.Embed(title="**Queue Continued:**", description="", color=0x670A0A))
                        embed_index += 1

                    embeds[embed_index].description += str1

                for i, embed, in enumerate(embeds, start=1):
                    embed.set_footer(text="Page " + str(i) + "/" + str(len(embeds)))
                    await ctx.send(embed=embed)
            else:
                await ctx.send("**No songs in queue.**")
        else:
            await ctx.send("**Not in a voice chat - no songs in queue.**")

    @commands.command()
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def shuffle(self, ctx):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.guild.id in self.is_playing:
            if self.queue[ctx.guild.id] != []:
                if is_admin == True or ctx.author.voice is not None:
                    if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                        if len(self.queue[ctx.guild.id]) > 1:
                            random.shuffle(self.queue[ctx.guild.id])
                            await ctx.invoke(self.client.get_command("queue"))
                        else:
                            await ctx.send("**Need more than one song in queue to shuffle.**")
                    else:
                        await ctx.send("**Can't shuffle the queue if you're not in the same voice channel.**")
                else:
                    await ctx.send("**Can't shuffle the queue if you're not in the same voice channel.**")
            else:
                await ctx.send("**Queue is empty.**")
        else:
            await ctx.send("**Not in a voice chat - queue is empty.**")

    @commands.command()
    @commands.bot_has_permissions(send_messages=True)
    async def clear(self, ctx):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.guild.id in self.is_playing:
            if self.queue[ctx.guild.id] != []:
                if is_admin == True or ctx.author.voice is not None:
                    if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                        self.queue[ctx.guild.id].clear()
                        await ctx.send("**Queue has been cleared.**")
                    else:
                        await ctx.send("**Can't clear the queue if you're not in the same voice channel.**")
                else:
                    await ctx.send("**Can't clear the queue if you're not in the same voice channel.**")
            else:
                await ctx.send("**Queue is already empty.**")
        else:
            await ctx.send("**Not in a voice chat - queue is already empty.**")

    @commands.command(aliases=["rm", "delete", "del"])
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def remove(self, ctx, pos):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.guild.id in self.is_playing:
            if self.queue[ctx.guild.id] != []:
                if is_admin == True or ctx.author.voice is not None:
                    if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                        if pos.isnumeric():
                            pos = int(pos)
                            if pos > 0 and pos <= len(self.queue[ctx.guild.id]):
                                pos -= 1
                                title = self.queue[ctx.guild.id][pos][1]
                                thumbnail = self.queue[ctx.guild.id][pos][4]
                                embed = discord.Embed(title="**Song Removed:**", description=self.has_star(title),
                                                      color=0x355E3B)
                                embed.set_thumbnail(url=thumbnail)
                                self.queue[ctx.guild.id].pop(pos)
                                await ctx.send(embed=embed)
                            else:
                                await ctx.send("**Position " + str(pos) + " is invalid.**")
                        else:
                            await ctx.send("**Invalid input.**")
                    else:
                        await ctx.send(
                            "**Can't remove a song from the queue if you're not in the same voice channel.**")
                else:
                    await ctx.send("**Can't remove a song from the queue if you're not in the same voice channel.**")
            else:
                await ctx.send("**Queue is empty.**")
        else:
            await ctx.send("**Not in a voice chat - queue is empty.**")

    @commands.command(aliases=["mv"])
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def move(self, ctx, pos1, pos2):
        await self.move_swap_helper(ctx, pos1, pos2, "move")

    @commands.command()
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def swap(self, ctx, pos1, pos2):
        await self.move_swap_helper(ctx, pos1, pos2, "swap")

    async def move_swap_helper(self, ctx, pos1, pos2, mode):
        is_admin = ctx.message.author.guild_permissions.administrator

        if ctx.guild.id in self.is_playing:
            if self.queue[ctx.guild.id] != []:
                if is_admin == True or ctx.author.voice is not None:
                    if is_admin == True or ctx.voice_client.channel == ctx.author.voice.channel:
                        if pos1.isnumeric() and pos2.isnumeric():
                            pos1 = int(pos1)
                            pos2 = int(pos2)
                            if pos1 > 0 and pos1 <= len(self.queue[ctx.guild.id]) and pos2 > 0 and pos2 <= len(
                                    self.queue[ctx.guild.id]) and pos1 != pos2:
                                pos1 -= 1
                                pos2 -= 1

                                if mode == "move":
                                    if pos1 < pos2:
                                        self.queue[ctx.guild.id].insert(pos2 + 1, self.queue[ctx.guild.id][pos1])
                                        self.queue[ctx.guild.id].pop(pos1)
                                    else:
                                        self.queue[ctx.guild.id].insert(pos2, self.queue[ctx.guild.id][pos1])
                                        self.queue[ctx.guild.id].pop(pos1 + 1)
                                elif mode == "swap":
                                    temp = self.queue[ctx.guild.id][pos1]
                                    self.queue[ctx.guild.id][pos1] = self.queue[ctx.guild.id][pos2]
                                    self.queue[ctx.guild.id][pos2] = temp

                                await ctx.invoke(self.client.get_command("queue"))
                            else:
                                await ctx.send("**Positions are not valid.**")
                        else:
                            await ctx.send("**Invalid inputs.**")
                    else:
                        await ctx.send("**Can't move or swap a video if you're not in the same voice channel.**")
                else:
                    await ctx.send("**Can't move or swap a video if you're not in the same voice channel.**")
            else:
                await ctx.send("**Queue is empty.**")
        else:
            await ctx.send("**Not in a voice chat - queue is empty.**")


async def setup(client):
    await client.add_cog(Music(client))