"""Plays an 8-second tone in a voice channel. No YouTube, no yt-dlp.

    1. Stop the main bot (Ctrl+C), because only one connection per server is allowed.
    2. Join the voice channel yourself.
    3. In Discord: User Settings > Advanced > Developer Mode on, then right-click the
       voice channel > Copy Channel ID.
    4. Run from the project folder (the `token` environment variable must be set):

           python scripts/voice_test.py PASTE_CHANNEL_ID

You should hear a steady beep for about 8 seconds.
"""
import asyncio
import logging
import os
import sys

import discord

if len(sys.argv) != 2:
  sys.exit("Usage: python scripts/voice_test.py CHANNEL_ID")

CHANNEL_ID = int(sys.argv[1])
client = discord.Client(intents=discord.Intents.default())


@client.event
async def on_ready():
  try:
    channel = client.get_channel(CHANNEL_ID)
    if channel is None:
      print("Can't see that channel. Check the ID and that the bot is in the server.")
      return
    voice = await channel.connect()
    print("Connected. Playing tone...")
    source = discord.FFmpegOpusAudio("sine=frequency=440:duration=8", before_options="-f lavfi", options="-vn")
    voice.play(source)
    while voice.is_playing():
      await asyncio.sleep(0.5)
    print("Tone finished.")
    await voice.disconnect()
  finally:
    await client.close()


client.run(os.environ["token"], log_level=logging.DEBUG)
