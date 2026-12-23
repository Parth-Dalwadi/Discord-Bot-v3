"""Small stand-ins for the Discord objects the cogs use, so commands run in tests without
connecting to Discord. They record what the bot did: messages sent, voice calls made.

Only the parts the bot actually touches are faked. Anything else raises AttributeError,
so a test fails loudly if the code starts using something new.
"""
import asyncio
import types


class FakeGuild:
    """A server. Its voice_client is CP3's voice connection there (None = not in voice)."""

    def __init__(self, id=1):
        self.id = id
        self.voice_client = None
        self.me = object()      # CP3's member object, only passed to permissions_for
        self.disconnects = 0    # how many times CP3 left voice here


class FakeChannel:
    """A voice channel."""

    def __init__(self, guild, name, can_join=True):
        self.guild = guild
        self.name = name
        self.members = []
        self.can_join = can_join

    def permissions_for(self, member):
        return types.SimpleNamespace(view_channel=self.can_join, connect=self.can_join, speak=self.can_join)

    async def connect(self):
        self.guild.voice_client = FakeVoiceClient(self.guild, self)
        return self.guild.voice_client

    def __repr__(self):
        return f"<channel {self.name}>"


class FakeVoiceClient:
    """CP3's voice connection. Records what the music code asks it to do."""

    def __init__(self, guild, channel):
        self.guild = guild
        self.channel = channel
        self.played = []        # every audio source passed to play()
        self.after = None       # the callback discord.py would run when the song ends
        self.paused = False
        self.connected = True
        self.stops = 0

    def play(self, source, after=None):
        self.played.append(source)
        self.after = after

    def stop(self):
        self.stops += 1

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def is_paused(self):
        return self.paused

    def is_connected(self):
        return self.connected

    async def move_to(self, channel):
        self.channel = channel

    async def disconnect(self):
        self.connected = False
        self.guild.voice_client = None
        self.guild.disconnects += 1


class FakeClient:
    """Stands in for the bot: finds cogs and commands by name, like commands.Bot does."""

    def __init__(self, loop=None):
        self.cogs = []
        self.loop = loop
        self.user = "CP3#0084"

    def add(self, cog):
        self.cogs.append(cog)
        return cog

    def get_cog(self, name):
        return next(cog for cog in self.cogs if type(cog).__name__ == name)

    def get_command(self, name):
        for cog in self.cogs:
            for command in cog.get_commands():
                if name == command.name or name in command.aliases:
                    return command
        return None

    def cog_of(self, command):
        return next(cog for cog in self.cogs if any(command is c for c in cog.get_commands()))


class FakeTyping:
    """What ctx.typing() returns: records "start"/"stop" in ctx.typing_log instead of
    showing "CP3 is typing..." in Discord. With ctx.typing_fails set, starting it raises,
    like Discord refusing the request."""

    def __init__(self, ctx):
        self.ctx = ctx

    async def __aenter__(self):
        if self.ctx.typing_fails:
            raise RuntimeError("simulated: Discord refused the typing request")
        self.ctx.typing_log.append("start")

    async def __aexit__(self, *exc_info):
        self.ctx.typing_log.append("stop")


class FakeContext:
    """A command's context: who ran it, where, and everything the bot sent back."""

    def __init__(self, client, guild, author_channel=None, admin=False):
        self.client = client
        self.guild = guild
        self.author = types.SimpleNamespace(
            voice=types.SimpleNamespace(channel=author_channel) if author_channel else None)
        self.message = types.SimpleNamespace(
            author=types.SimpleNamespace(guild_permissions=types.SimpleNamespace(administrator=admin)))
        self.sent = []
        self.typing_log = []
        self.typing_fails = False

    def typing(self):
        return FakeTyping(self)

    @property
    def voice_client(self):
        return self.guild.voice_client

    async def send(self, content=None, embed=None, file=None):
        self.sent.append(embed if embed is not None else file if file is not None else content)

    async def invoke(self, command, *args):
        await command.callback(self.client.cog_of(command), self, *args)


def call(cog, name, ctx, *args):
    """Runs one of a cog's commands, e.g. call(music, "skip", ctx)."""
    command = next(c for c in cog.get_commands() if c.name == name)
    asyncio.run(command.callback(cog, ctx, *args))
