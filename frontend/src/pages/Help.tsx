import { ReactNode, useEffect, useMemo, useState } from 'react'
import { Link, Navigate, NavLink, useLocation, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowUpCircle,
  CalendarDays,
  ChevronRight,
  ExternalLink,
  Eye,
  Globe,
  Info,
  ListVideo,
  MonitorPlay,
  Rocket,
  Search,
  Shield,
  ShieldCheck,
  Tv,
  KeyRound,
} from 'lucide-react'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'
import { useTvToys } from '../store/theme'

const REPO = 'https://github.com/mzac/otadeck'

interface Topic {
  id: string
  title: string
  icon: typeof Info
  /** Extra words people might search for. */
  keywords: string
  adminOnly?: boolean
  body: ReactNode
}

function FixedTvs() {
  const n = useTvToys((s) => s.fixed)
  return <span data-testid="tvs-fixed">{n}</span>
}

function Steps({ children }: { children: ReactNode }) {
  return <ol className="list-decimal pl-5 space-y-1.5">{children}</ol>
}

function Q({ q, children }: { q: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <div className="font-medium text-gray-100">{q}</div>
      <div className="text-muted">{children}</div>
    </div>
  )
}

function AdminOnly({ children }: { children: ReactNode }) {
  return useAuth((s) => s.user?.is_admin) ? <>{children}</> : null
}

function Key({ children }: { children: ReactNode }) {
  return <b className="text-gray-100 font-medium">{children}</b>
}

const TOPICS: Topic[] = [
  {
    id: 'start',
    title: 'Getting started',
    icon: Rocket,
    keywords: 'first time begin setup install home screen app phone',
    body: (
      <div className="space-y-3">
        <p>OTADeck plays live TV from your HDHomeRun in any web browser: computer, phone or tablet. Nothing to install.</p>
        <Steps>
          <li>Open <Key>Watch</Key> and tap a channel in the <i>What's on now</i> grid (or in the channel list, if you switched the grid off or to <i>both</i>).</li>
          <li>Streams start muted because browsers require it. Tap <Key>Tap to unmute</Key> once.</li>
          <li>Use <Key>Guide</Key> to see what's on now and later.</li>
        </Steps>
        <p>
          <Key>Tip:</Key> add OTADeck to your phone's home screen to use it like an app. On iPhone: Share →{' '}
          <i>Add to Home Screen</i>. On Android: ⋮ → <i>Add to Home screen</i>.
        </p>
      </div>
    ),
  },
  {
    id: 'watch',
    title: 'Watching TV',
    icon: MonitorPlay,
    keywords: 'cc caption captions subtitles sap audio language sync synced step delay knobs whack rabbit ears antenna trouble hold watching viewers live badge dimmed busy play tile multi four 4 six 6 nine 9 players per screen keyboard number keys grid sound audio mute unmute volume louder quieter slider keys arrow pause resume live go live stop fullscreen theater shift rearrange drag swap quality data gear settings menu stats nerds move reorder theme dark light retro crt tv appearance',
    body: (
      <div className="space-y-4">
        <Q q="Change channel">Tap another channel in the list. It replaces the highlighted tile.</Q>
        <Q q="Watch several channels at once">
          Tap <Key>+</Key> next to a channel to open it in a new tile: as many channels at once as you have tuners,
          4 on one screen, or 6 or 9 on a big screen with a mouse (Settings → Appearance → <i>Players per screen</i>). The highlighted tile is the one you hear: tap any tile to switch the sound to it.
        </Q>
        <Q q="What's on now grid and Recently watched">
          When nothing is playing, Watch shows a box for every channel with its logo, what is on now, how far through it is
          and what comes next. Tap a box to watch; tap the star to favorite. Press <Key>/</Key> to search, then <Key>Enter</Key> to
          watch the first match. Under <Key>Recently watched</Key>, tap the small ✕ on a channel to remove it from the list, or <Key>Clear all</Key> to empty it (with Undo). On large screens, the slider at the top right makes the cards bigger or smaller.
          Change or turn off the grid in <Key>Settings → Appearance</Key> (On, On with channel list, Large screens only, Off; per device). With the list beside the grid, the list's search box filters both, and its + button opens a channel in an extra tile. On phones and small windows the list is not shown beside the grid. Each channel has its own colour, the same in the grid and the list, so you can spot a favorite at a glance.
        </Q>
        <Q q="Pause and resume">
          Tap ⏸ on a tile. When you press ▶ again you continue where you left off, up to about a minute back.
        </Q>
        <Q q="Catch up to live">
          A red <Key>● LIVE</Key> means you're watching live. When you're behind, it turns into <Key>Go live · -20s</Key>; tap
          it to jump to the live picture.
        </Q>
        <Q q="Several screens play in step">
          Everyone watching the same channel sees the same moment, within a fraction of a second, so a goal doesn't reach the
          kitchen before the living room. OTADeck does it by nudging playback speed by a few percent (you won't hear it) and
          plays about 7 seconds behind the antenna to leave room for that. If you pause a tile it stays behind until you tap{' '}
          <Key>Go live</Key>, which rejoins the shared picture. Gear → <i>Stats</i> shows how close this tile is.
        </Q>
        <Q q="See what others are watching">
          Channels someone is watching show a red <Key>● 2 watching</Key> in the channel list and the guide, and the tuner counter in the
          header updates by itself, no reload needed. Anyone can join a channel that is already playing without using another tuner.
          When every tuner is busy, the other channels fade out: only channels already playing can be watched until someone stops.
          You only ever see how many are watching, never who.
        </Q>
        <Q q="Stop">
          Tap the ✕ in the top-right corner of a tile to stop it and free the tuner for someone else. With several tiles open, <Key>Stop all</Key> closes
          them all. Leaving the Watch page also stops your streams; they start again when you come back.
          Reloading the page brings your tiles back, while opening OTADeck in a new tab or another day starts with an empty
          screen, so nothing grabs a tuner until you pick a channel.
        </Q>
        <Q q="Quality, captions, stats and moving tiles (the gear)">
          Tap <Key>⚙</Key> at the bottom right of a tile to open its menu: <i>Quality</i> (for this tile only; its stream
          restarts, the other tiles keep playing), <i>Captions</i> (off, on, or a specific caption track when the channel
          has several), <i>Stats for nerds</i> (a small overlay with the stream details; press <Key>i</Key>) and, with two or
          more tiles, <i>Move</i> to put the tile left, right or at a position. On a phone the menu opens from the bottom of
          the screen. Press <Key>Esc</Key> or tap outside it to close it.
        </Q>
        <Q q="Volume">
          Every tile has its own volume, so with <i>Hear all</i> you can balance channels against each other. A new tile starts at
          the volume you used last on this device. With a mouse, hover over the speaker at the bottom of a tile and a slider
          slides out: drag it, or scroll the mouse wheel over the speaker (steps of 5). Drag it to 0 to silence the tile;
          the speaker button mutes, and unmutes back to the previous volume. On touch screens open the tile's <Key>⚙</Key> menu
          and use <i>Volume</i>. Keys, for the tile you hear: <Key>↑</Key> / <Key>+</Key> louder, <Key>↓</Key> / <Key>-</Key> quieter
          (steps of 5), <Key>m</Key> mute. With Retro TV on, the green on-screen display shows the level.{' '}
          <b>On iPhone and iPad use the side buttons; OTADeck can only mute.</b>
        </Q>
        <Q q="Captions (subtitles)">
          Tap the <Key>CC</Key> button on a tile (or press <Key>c</Key>) to show the channel's captions, big and at the bottom
          of the picture. To choose when they appear automatically, use{' '}
          <Link className="text-accent hover:underline" to="/settings/playback">Settings → Playback</Link> → <i>Closed captions</i>.
          To change how they look (size, colour, edge, background and font, with a live preview), use{' '}
          <Link className="text-accent hover:underline" to="/settings/playback">Settings → Playback</Link> → <i>Caption style</i>.
          It is remembered on this device only. When an iPhone plays a tile in its own full-screen player, iOS draws the
          captions itself with your system style: change it in iOS <i>Settings → Accessibility → Subtitles &amp; Captioning</i>.
          If you turn captions on and the channel has none, OTADeck tells you. Not every show has captions.
        </Q>
        <Q q="Second audio (SAP)">
          Some channels broadcast a second audio program, such as Spanish or French, or a narrated "audio description". When a
          channel has one, the tile's <Key>⚙</Key> menu shows an <i>Audio</i> row; pick a track and it switches at once without
          restarting the picture. To start on your language automatically, set{' '}
          <Link className="text-accent hover:underline" to="/settings/playback">Settings → Playback</Link> →{' '}
          <i>Preferred audio language</i> (it only applies to channels that have that language). Channels with a single audio
          track show no Audio row. In an external player, add <code>&amp;audio=spa</code> to a transcoded playlist link; the
          original-quality link keeps every track for your player to choose from.
        </Q>
        <Q q="More players on a big screen">
          On a large screen with a mouse (window at least 1280 pixels wide), <Key>Settings → Appearance</Key> offers{' '}
          <i>Players per screen</i>: 4 (default), 6 (3×2) or 9 (3×3). The choice is remembered on this device only. Tiles from the
          fifth on start at Low quality to save CPU and bandwidth; change one from its ⚙ menu. Tuners, the transcode limit and the
          usual messages still apply. If the window gets smaller, tiles already playing keep playing, but no new ones beyond 4 can be added.
        </Q>
        <Q q="Keyboard shortcuts">
          <Key>1</Key> to <Key>9</Key> select that tile (the one you hear), <Key>Shift</Key>+<Key>F</Key> full screen for all tiles,{' '}
          <Key>PageUp</Key> / <Key>PageDown</Key> change channel, <Key>/</Key> search, and for the selected tile: <Key>Space</Key> pause,{' '}
          <Key>m</Key> mute, <Key>f</Key> fullscreen, <Key>c</Key> captions, <Key>i</Key> stats, <Key>↑</Key> / <Key>↓</Key> volume.
        </Q>
        <Q q="Rearrange tiles">
          On a computer, drag the grip at the top left of a tile onto another tile to swap them (the target lights up).
          On a phone, open the tile's ⚙ menu and choose <i>Move</i>. Pictures keep playing while you move them.
        </Q>
        <Q q="Fullscreen">
          Double-click the picture, or tap ⛶, for one tile. To fill the screen with all your tiles press <i>Full screen</i>{' '}
          above them, or <Key>Shift</Key>+<Key>F</Key>: two tiles sit side by side (stacked on a tall screen), three show one
          large and two small, four make a 2×2 grid, five or six a 3×2 grid and seven to nine a 3×3 grid. Esc or <i>Exit</i> goes back. iPhone can't take a whole grid
          fullscreen, so it opens a full-window view with the same layouts.
        </Q>
        <Q q="Dark, light or match my device">
          <Link className="text-accent hover:underline" to="/settings/appearance">Settings → Appearance</Link> → <i>Theme</i>.
          <Key>Match device</Key> switches between light and dark by itself when your phone or computer does (for example at
          sunset). The sun/moon button at the top still flips it, and then keeps your choice. It is remembered on each device.
        </Q>
        <Q q="Retro TV mode">
          For fun: <Link className="text-accent hover:underline" to="/settings/appearance">Settings → Appearance</Link> →{' '}
          <i>Retro TV mode</i> shows each picture on an old 4:3 tube TV, cropped to fit, with scanlines and a little grain. When a
          tile starts or changes channel you get a short burst of static and a green channel number in the corner for a few
          seconds, like old Sony sets. Captions and buttons stay sharp on top. It is off by default and remembered per device.
          <br />
          Pick a look with the preset chips (<i>Classic</i>, <i>Clean 80s Trinitron</i>, <i>Worn 70s set</i>, <i>VHS night</i>), or open{' '}
          <i>Customize effects</i> to set each effect yourself: scanlines, phosphor mask, glow, tube curve, snow, flicker and hum bar,
          VHS tracking, colour (normal, warm, washed-out), plus <i>vertical hold</i> and <i>horizontal hold</i>. Every slider goes from
          0 (off) to 100. With a hold slider up, the picture is steady most of the time, rolls once on every channel change, and now
          and then slips sideways or rolls up, then locks again (the higher, the more often). You can also turn the 4:3 screen, the
          channel-change static, the on-screen display (channel number, MUTE, volume) and the power-on warm-up on or off. The preview
          in Settings uses colour bars, not a real channel. Changing any control switches the preset to <i>Custom</i>.
          <br />
          If your device asks for reduced motion, the moving effects (hold, flicker, grain, tracking, static, warm-up) stay off.
          On iPhone, fullscreen uses the system player, so the effects only show in the page, not in fullscreen.
        </Q>
        <Q q="Black and white, and old camera effects">
          In <Link className="text-accent hover:underline" to="/settings/appearance">Settings → Appearance</Link> with Retro TV mode on,{' '}
          <i>Colour</i> now has <i>Black &amp; white</i>, and there are two more presets: <i>60s black &amp; white set</i> and{' '}
          <i>70s studio camera</i>. Tick <i>Camera and signal effects (uses more graphics power)</i> to add five sliders under{' '}
          <i>Customize effects</i>: <i>Colour fringes</i> (red and blue outlines around people, like a three-tube TV camera that is
          slightly out of line), <i>Comet tails</i> (bright things leave a fading trail, like camera tube lag), <i>Blooming</i> (bright
          spots glow), <i>Ghosting</i> (a faint copy a little to the right, like an antenna echo) and <i>Chroma bleed</i> (colour
          smears sideways, like old composite video). They are drawn by your graphics chip, so they are off by default; on a phone or
          tablet they run on at most two tiles, and with three or four tiles on a computer comet tails are left off on the last two.
          If your device cannot do it, Settings says <i>Not supported on this device</i> and you keep the normal Retro TV look.
          With reduced motion on, comet tails stay off.
        </Q>
        <Q q="Retro TV: knobs and TV trouble">
          With Retro TV mode on, two extra options appear in <Link className="text-accent hover:underline" to="/settings/appearance">Settings → Appearance</Link>.{' '}
          <i>Show TV knobs in fullscreen</i> puts an 80s-style panel along the bottom of a fullscreen picture (it hides after a few seconds;
          move the mouse or tap to bring it back). <b>Volume</b> turns the tile's volume up
          and down (the same volume as the slider; it isn't shown on iPhone and iPad, where web pages can't set volume). <b>Color</b> turns the
          colour down (all the way is black and white) or up, <b>Hue</b> shifts the tint (faces go green or purple, like an old set; the middle
          is as broadcast), and the <b>Color · B&amp;W</b> switch flips to black and white. These are remembered on this device. <b>V-Hold</b>,{' '}
          <b>H-Hold</b> and the antenna hold the picture steady: turn one off its spot and the picture rolls, tears or fills with snow, and
          they fix TV trouble (below). Each knob works with the arrow keys, the mouse wheel,
          dragging round in a circle, or tapping its left or right half. <i>TV trouble</i> (Off, Now and then, Often) makes the picture go wonky now and
          then, like old sets did. It only affects how the picture looks, never the stream or your tuner, and never in the first minute of a channel.
          <ul className="list-disc pl-5 mt-2 space-y-1">
            <li><b>Rolling picture</b>: turn <b>V-Hold</b> until the roll slows and locks. Or give the TV a whack (it works half the time).</li>
            <li><b>Picture tearing sideways</b>: turn <b>H-Hold</b> to the sweet spot, or whack it.</li>
            <li><b>Bad reception</b> (snow): press <b>Adjust antenna</b> and drag the rabbit ears left and right. The snow clears near the right angle.</li>
            <li><b>Shrunken, dim picture</b>: press <b>Give it a whack</b>. It usually works, and the third whack always does.</li>
          </ul>
          Outside fullscreen a small <b>Fix TV</b> button appears on the tile with the same fixes. With reduced motion on, only snow and the shrunken
          picture happen. <i>Knob and TV sounds</i> adds a click, a thump and a hiss (never on a muted tile). TVs fixed on this device: <FixedTvs />.
        </Q>
        <Q q="Use less data on mobile">
          <Link className="text-accent hover:underline" to="/settings/playback">Settings → Playback</Link> →{' '}
          <i>Low · 360p</i>.
        </Q>
      </div>
    ),
  },
  {
    id: 'guide',
    title: 'Guide and favorites',
    icon: CalendarDays,
    keywords: 'epg schedule program show listings star favourite favorite filter',
    body: (
      <div className="space-y-4">
        <Q q="See what's on">
          Open <Key>Guide</Key>. The red line is now. Scroll sideways for later; more is loaded as you go. Tap a show for
          details, then <Key>Watch now</Key> or <Key>Add tile</Key>.
        </Q>
        <Q q="Favorites">
          Tap ☆ next to a channel, in the Guide or the channel list, to make it a favorite. Turn on the{' '}
          <Key>★ Favorites</Key> filter to show only those channels; it applies to both the Guide and the channel list.
          Favorites belong to your account, so they follow you to every device. Other choices, such as video quality, captions, the
          ★ Favorites filter and the theme and Retro TV mode, are remembered separately on each device.
        </Q>
        <Q q="Sign out, password and theme">
          The round person button at the top right opens a menu with your name, <Key>Account settings</Key> (password and
          two-factor) and <Key>Sign out</Key>. Guests see <Key>Sign in</Key> instead. While an admin is using View as, the menu also
          has <Key>Exit view as</Key>. The sun/moon button just to its left switches between light and dark.
        </Q>
        <Q q="Search">The channel list's search box finds channel numbers, names and shows that are on now.</Q>
      </div>
    ),
  },
  {
    id: 'apps',
    title: 'Use with other apps (VLC, TiviMate, Kodi…)',
    icon: ListVideo,
    keywords: 'm3u m3u8 playlist iptv xmltv epg vlc kodi tivimate jellyfin plex channels emby link url stream external',
    body: (
      <div className="space-y-4">
        <p>
          Go to <Link className="text-accent hover:underline" to="/settings/apps">Settings → Other apps</Link> →{' '}
          <Key>Create my links</Key>. You get:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li><Key>All channels</Key> and <Key>Favorites</Key>: M3U playlists for IPTV apps.</li>
          <li><Key>TV guide (XMLTV)</Key>: the program guide for those apps.</li>
          <li><Key>Link for a single channel</Key>: open one channel in VLC or any player.</li>
        </ul>
        <Q q="VLC">
          <i>Media → Open Network Stream</i>, paste a single-channel link or a playlist link.
        </Q>
        <Q q="TiviMate, IPTV Smarters, Kodi (PVR IPTV Simple Client)">
          Add a playlist, choose <i>M3U URL</i>, and paste the <Key>All channels</Key> or <Key>Favorites</Key> link. The guide
          is usually picked up automatically; if not, paste the <Key>TV guide</Key> link as the EPG/XMLTV source.
        </Q>
        <Q q="Jellyfin / Emby">
          Live TV → Tuner devices → add <i>M3U Tuner</i> with the playlist link; then TV guide data providers → <i>XMLTV</i>{' '}
          with the guide link.
        </Q>
        <Q q="Plex or Channels DVR">
          These talk to your HDHomeRun directly and don't need OTADeck. Add the HDHomeRun itself in their settings.
        </Q>
        <Q q="Which quality should I pick?">
          <Key>Original</Key> sends the broadcast untouched. It uses no CPU on the server, but about 8–19 Mbit/s, so it's best for
          TVs at home. <Key>Low/Medium/High</Key> converts it to a smaller stream for phones or watching away from home.
        </Q>
        <div className="flex gap-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-gray-200">
          <Shield className="w-4 h-4 text-warning flex-shrink-0 mt-0.5" />
          <div>
            The links contain a private key: anyone who has them can watch through your account. Share them like a password.{' '}
            <Key>New key</Key> stops all old links, and <Key>Turn off</Key> disables them. Streams from other apps count toward the
            stream limit like any other.
          </div>
        </div>
      </div>
    ),
  },
  {
    id: 'away',
    title: 'Watching away from home',
    icon: Globe,
    keywords: 'away remote outside travel vacation hotel vpn tailscale wireguard openvpn mobile data cellular 4g 5g lte internet abroad',
    body: (
      <div className="space-y-4">
        <p>
          Connect to your home network with a <b>VPN</b>, then open OTADeck at the same address you use at home. Everything
          works as on your couch: live TV, the guide and your favorites.
        </p>
        <Q q="Which VPN?">
          <a className="text-accent hover:underline" href="https://tailscale.com" target="_blank" rel="noreferrer">
            Tailscale
          </a>{' '}
          is the easiest: install it on the OTADeck server and on your phone, and sign in on both. WireGuard or OpenVPN on
          your router or firewall works just as well (many routers have one built in).
        </Q>
        <Q q="How much data does it use?">
          About 0.4 GB per hour at <Key>Low · 360p</Key>, 0.9 GB at <Key>Medium · 540p</Key> and 1.6 GB at{' '}
          <Key>High · 720p</Key>. Pick it in{' '}
          <Link className="text-accent hover:underline" to="/settings/playback">
            Settings → Playback
          </Link>
          ; it's remembered per device, so your phone can use Low while the TV at home stays on High.
        </Q>
        <Q q="Can I use my playlist links away from home?">
          Yes, over the VPN. Choose <Key>Low</Key> or <Key>Medium</Key> in the link rather than <Key>Original</Key>, which uses
          8–19 Mbit/s.
        </Q>
        <Q q="Does it use a tuner?">
          Yes, like anyone at home. If someone at home is already watching that channel, you share their tuner.
        </Q>
        <div className="flex gap-2 rounded-md border border-warning/40 bg-warning/10 p-3">
          <Shield className="w-4 h-4 text-warning flex-shrink-0 mt-0.5" />
          <div>
            Don't forward OTADeck's port on your router: that puts your sign-in page on the open internet. Without a VPN, your
            admin should put OTADeck behind HTTPS with a reverse proxy (see the deployment guide).
          </div>
        </div>
      </div>
    ),
  },
  {
    id: 'devices',
    title: 'Several HDHomeRuns',
    icon: Tv,
    adminOnly: true,
    keywords: 'several multiple more than one second two hdhomerun devices add remove unplugged offline tuners pool share total find discover address',
    body: (
      <div className="space-y-4">
        <Q q="Add a second HDHomeRun">
          Settings → Admin → <Key>HDHomeRun</Key>. Press <Key>Find devices</Key> and then <Key>Add</Key> next to the new one, or
          type its IP address and press <Key>Add device</Key>. Its channels show up straight away, with no restart. Run{' '}
          <Key>Scan channels</Key> on the new device if it has none yet. To stop using a device, press <Key>Remove</Key> on its
          card: its channels go away, and the device itself isn't changed. If your devices are set with the{' '}
          <code className="font-mono text-gray-200">HDHOMERUN_HOST</code> setting on the server, the list is locked here and has
          to be changed there.
        </Q>
        <Q q="How the tuners are shared out">
          OTADeck treats all your tuners as one pool, so you can watch as many different channels at once as you have tuners
          in total (4 on one screen, up to 9 on big screens). The counter at the top (for example <i>5/8 tuners</i>) is the total across devices.
          When someone opens a channel, OTADeck uses the device with the most free tuners that carries it, and tries the next
          one if that device is busy. People watching the same channel share one tuner. <Key>Active streams</Key> shows which
          device each stream is on. <Key>Tuner limit</Key> is a total across devices: leave it at the total to use every tuner,
          or lower it to keep some free for TVs.
        </Q>
        <Q q="What if one is unplugged?">
          Everything on your other devices keeps working. Channels that are only on the missing device show as unavailable, and
          the device is marked <i>Offline</i> in Settings. When it is plugged back in, OTADeck notices by itself within a few
          seconds; there is nothing to restart. Each device also has its own firmware update notice and its own channel scan.
        </Q>
      </div>
    ),
  },
  {
    id: 'guests',
    title: 'Watching as a guest',
    icon: Eye,
    keywords: 'guest visitor friend no account sign in watch as guest limited tuner family',
    body: (
      <div className="space-y-4">
        <Q q="What is a guest?">
          If the admin turned it on, the sign-in page has a <Key>Watch as guest</Key> button. A guest needs no account and is
          signed out after 12 hours.
        </Q>
        <Q q="What can a guest do?">
          Watch channels, use the guide, and change quality, captions and the theme on their own device. Favorites are kept in
          that browser only. Guests have no app links, no account and no admin pages, and they can't see anything about the tuner.
        </Q>
        <Q q="Why is the + button greyed out for a guest?">
          A guest can have only as many channels open at once as the admin allows (often just one). When that many are
          open, every <Key>+</Key> is greyed out: hover it (or tap it on a phone) to see why. Tap a channel in the list to
          switch the current tile to it instead.
        </Q>
        <Q q="Why can't a guest start another channel?">
          Guests may use only a few tuners (the admin chooses how many), and one tuner is always kept free for signed-in people.
          A guest can still join any channel that is already playing. If a family member needs a tuner and none is free,
          the guests' newest channel stops (the guest sees “A family member needed this tuner”) and the family member gets it.
        </Q>
        <AdminOnly>
          <Q q="Turning guest access on">
            Settings → Admin → <Key>Users</Key> → <Key>Guest access</Key>. Set <Key>Tuners guests may use</Key> there too.
            Active streams shows guests as “Guest (address)”. Turning it off signs every guest out and stops their streams.
            To switch it on or off from the server instead, set <code className="font-mono text-gray-200">GUEST_ACCESS</code>.
          </Q>
        </AdminOnly>
      </div>
    ),
  },
  {
    id: 'twofactor',
    title: 'Two-factor sign-in',
    icon: ShieldCheck,
    keywords: '2fa two factor authenticator app totp code security recovery codes lost phone locked out qr',
    body: (
      <div className="space-y-4">
        <Q q="What is it?">
          With two-factor sign-in you type your password and then a 6-digit code from an app on your phone. A stolen password
          alone no longer gets anyone in. It is optional for accounts with a password.
        </Q>
        <Q q="Setting it up">
          <Steps>
            <li>Install an authenticator app on your phone (Google Authenticator, Microsoft Authenticator, Authy, 1Password, Aegis…).</li>
            <li>Open Settings → <Key>Account</Key> → <Key>Two-factor sign-in</Key> → <Key>Turn on</Key>.</li>
            <li>Scan the picture with the app, or type the key under it. Then enter the 6-digit code the app shows.</li>
            <li>Save the 10 <Key>recovery codes</Key> (copy or download them). They are shown only once.</li>
          </Steps>
        </Q>
        <Q q="Signing in">
          Enter your username and password, then the code from the app. Codes change every 30 seconds, and each one works once,
          so wait for the next code if you just used it.
        </Q>
        <Q q="I lost my phone">
          On the code screen choose <Key>Use a recovery code</Key> and enter one of your saved codes (each works once). Then make
          new codes under Settings → Account. If you have no codes either, ask an admin to use <Key>Reset 2FA</Key> next to your name
          in Settings → Users. You then sign in with just your password and can set it up again.
        </Q>
        <Q q="Turning it off or getting new recovery codes">
          Settings → Account → Two-factor sign-in. Turning it off needs your password and a current code. Changing your password
          keeps two-factor on.
        </Q>
        <AdminOnly>
          <Q q="Admins: requiring it, and lockouts">
            Settings → <Key>Users</Key> has <Key>Require two-factor for admins</Key>: an admin without it is sent to set it up
            right after signing in and can't use OTADeck until they do. If the only admin is locked out, run
            {' '}<code className="font-mono text-gray-200">docker compose exec otadeck python -m backend.cli reset-2fa admin</code>.
          </Q>
        </AdminOnly>
      </div>
    ),
  },
  {
    id: 'sso',
    title: 'Signing in with your provider (SSO)',
    icon: KeyRound,
    keywords: 'sso single sign-on oidc openid connect authentik keycloak authelia pocket id google microsoft login provider groups redirect uri',
    body: (
      <div className="space-y-4">
        <Q q="Signing in">
          If your admin set it up, the sign-in page has a button <Key>Sign in with …</Key> above the password form. Press it, sign in
          at your provider if asked, and you come back signed in. You don't need an OTADeck password.
        </Q>
        <Q q="It says to ask my admin, or that I'm not in a group">
          Your provider knows you, but OTADeck has no account for you yet (or your group isn't allowed). Ask the admin to add you
          or to give you access.
        </Q>
        <AdminOnly>
          <Q q="Admins: setting it up">
            <Steps>
              <li>At your provider (Authentik, Keycloak, Authelia, Pocket ID, Google…) create an OpenID Connect client for OTADeck.</li>
              <li>Open Settings → <Key>Sign-in</Key> and copy the <Key>Redirect URI</Key> into that client.</li>
              <li>Enter the issuer URL, client ID and client secret, then <Key>Save</Key>. The button appears on the sign-in page.</li>
              <li>Choose who may sign in (<Key>Allowed groups</Key>), who becomes admin (<Key>Admin groups</Key>) and whether new people get an account automatically.</li>
            </Steps>
            Fields set by <code className="font-mono text-gray-200">OIDC_…</code> variables on the server are locked here. Keep the password
            form until you have signed in as an admin through your provider. <Key>Hide password sign-in</Key> only takes effect after that,
            and <code className="font-mono text-gray-200">LOCAL_LOGIN=true</code> on the server always brings the form back if you get locked out.
          </Q>
        </AdminOnly>
      </div>
    ),
  },
  {
    id: 'homeassistant',
    title: 'Using OTADeck in Home Assistant',
    icon: KeyRound,
    keywords: 'home assistant ha app add-on addon ingress sidebar supervisor options ha_admins public_url',
    body: (
      <div className="space-y-4">
        <Q q="Signing in">
          Open OTADeck from the Home Assistant sidebar and you are signed in as your Home Assistant user, with no password. Your first
          visit creates your account as a viewer. TVs, VLC and other browsers use OTADeck's own port (usually 8000) with a normal
          OTADeck account or playlist link.
        </Q>
        <AdminOnly>
          <Q q="Admins: options">
            Device address, tuner limit, quality, public address and log level are the app's options in Home Assistant (Settings → Apps →
            OTADeck → Configuration); they are greyed out here. People listed in <code className="font-mono text-gray-200">ha_admins</code>{' '}
            (Home Assistant usernames) become admins the next time they open OTADeck, and others who are not listed go back to viewer.
            The last admin is never demoted. Set <code className="font-mono text-gray-200">public_url</code> to the address of OTADeck's own port
            so playlist links work on your TVs.
          </Q>
        </AdminOnly>
      </div>
    ),
  },
  {
    id: 'admin',
    title: 'For admins: tuner, users and limits',
    icon: Shield,
    adminOnly: true,
    keywords: 'backup export import restore upgrade download admin administrator settings hdhomerun several multiple two devices ip address find discover scan users accounts viewer role password reset limit streams public_url environment',
    body: (
      <div className="space-y-4">
        <Q q="Connect the HDHomeRun">
          Settings → Admin → <Key>HDHomeRun</Key> → <Key>Find devices</Key>, then <Key>Add</Key> next to yours. Or type its IP
          address (look in your router's device list) and press <Key>Add device</Key>. Fields greyed out are set by environment variables.
        </Q>
        <Q q="More than one HDHomeRun">
          See <Link className="text-accent hover:underline" to="/help/devices">Several HDHomeRuns</Link>.
        </Q>
        <Q q="Channels missing?">Run <Key>Scan channels</Key> on the same page (once per HDHomeRun). It takes a few minutes.</Q>
        <Q q="Users">
          Settings → Admin → <Key>Users</Key>. <i>Viewers</i> can watch, use the guide, favorites and their own app links.{' '}
          <i>Admins</i> can also change device settings, stop anyone's stream and manage users. <Key>Reset password</Key> makes
          that person pick a new one at their next sign-in.
        </Q>
        <Q q="View as">
          To see OTADeck the way others do, open Settings → Admin → <Key>Users</Key> (or Settings → <Key>Account</Key>) and press{' '}
          <Key>View as viewer</Key> or <Key>View as guest</Key>. An amber bar at the top says who you are viewing as; admin pages
          are closed until you press <Key>Exit</Key>. You stay signed in, and anything you play is your own stream.
        </Q>
        <Q q="Stream limit">
          <Key>Tuner limit</Key> is shared by everyone. By default OTADeck may use every tuner of every
          HDHomeRun it can reach; pick a smaller number to leave some for TVs and other apps. People watching the same channel
          share one tuner. See who's watching under <Key>Active streams</Key>,
          and stop streams there; <Key>Stop channel</Key> frees the tuner straight away. The counter at the top shows the tuners
          OTADeck uses; hover over it to see how many your HDHomeRuns have free (TVs and other apps use tuners too).
        </Q>
        <Q q="Busy server">
          Turning live video into something a browser can play takes processor power. OTADeck runs at most 4 of these at once
          (the <code className="font-mono text-gray-200">MAX_TRANSCODES</code> setting). When they are all in use, a new viewer
          of a channel that is already playing at another quality joins that one instead (the tile shows the quality it got).
          Otherwise they see “The server is busy”.
        </Q>
        <Q q="Backups and upgrades">
          Settings → Admin → <Key>Backup</Key> → <Key>Download backup</Key> saves a zip with your users, favorites, settings and
          sign-in secret. Keep it private. Before an upgrade that changes the database, OTADeck also saves a copy by itself in the{' '}
          <code className="font-mono text-gray-200">backups</code> folder of its data. The downloaded file is named like{' '}
          <code className="font-mono text-gray-200">otadeck-backup-20260101T120000Z.zip</code>. To restore, stop OTADeck first and run{' '}
          <code className="font-mono text-gray-200">python -m backend.cli restore /in/YOUR-FILE.zip</code> on the server (see the
          deployment guide). Going back to an older version is not supported.
        </Q>
        <Q q="Exporting and importing settings and users">
          Settings → Admin → <Key>Backup</Key> also has <Key>Export settings and users</Key>. It saves a small JSON file with your
          settings (devices, guest access, sign-in settings) and your users (role, favorites, preferences, single sign-on links).
          Tick <Key>Include password hashes</Key> only if you want people to keep their passwords: the hashes are sensitive, so keep the
          file private. Without them, imported users get a one-time password that is shown once, and must change it. The file never
          contains the sign-in secret, playlist links, the single sign-on client secret or two-factor data, so everyone sets up
          two-factor again after an import. To import, choose the file and read the preview. <Key>Merge</Key> adds missing users and
          updates settings; <Key>Replace</Key> also removes users who are not in the file (never you, and never the last admin).
          OTADeck saves a backup first, and skips settings that are fixed by environment variables. Use a backup zip to restore
          everything on the same server; use an export to move settings and users to a new install.
          On the server: <code className="font-mono text-gray-200">python -m backend.cli export-config</code> and{' '}
          <code className="font-mono text-gray-200">import-config FILE</code>.
        </Q>
        <Q q="Behind a reverse proxy and sign-in blocks everyone at once?">
          OTADeck only believes the visitor's real address from a proxy you have named. Set the{' '}
          <code className="font-mono text-gray-200">TRUSTED_PROXIES</code> environment variable to the proxy's address or network, for
          example <code className="font-mono text-gray-200">172.16.0.0/12</code>. Left empty, everyone behind the proxy counts as one
          visitor, so a few wrong passwords can slow sign-in for all of them.
        </Q>
        <Q q="Saving a change says “Cross-site request refused”">
          OTADeck refuses changes that another website tries to make in your name. On an older browser behind a proxy it can
          mistake you for one: let the proxy pass the original address (the example configs do) or set{' '}
          <code className="font-mono text-gray-200">PUBLIC_URL</code>. How OTADeck protects accounts is described in{' '}
          <code className="font-mono text-gray-200">docs/security.md</code>.
        </Q>
        <Q q="Locked out?">
          On the server: <code className="font-mono text-gray-200">docker exec otadeck python -m backend.cli reset-password admin NEWPASS</code>
        </Q>
        <Q q="App links show the wrong address">
          Set the <code className="font-mono text-gray-200">PUBLIC_URL</code> environment variable, for example{' '}
          <code className="font-mono text-gray-200">https://tv.example.com</code>.
        </Q>
      </div>
    ),
  },
  {
    id: 'updates',
    title: 'Updates',
    icon: ArrowUpCircle,
    keywords: 'update upgrade new version release firmware hdhomerun github docker pull',
    body: (
      <div className="space-y-4">
        <p>
          Admins see an <Key>Update available</Key> badge at the top when there's something new. Details are in{' '}
          <Link className="text-accent hover:underline" to="/settings/updates">Settings → Updates</Link>.
        </p>
        <Q q="Update OTADeck">
          On the server: <code className="font-mono text-gray-200">docker compose pull &amp;&amp; docker compose up -d</code>{' '}
          (or pull the new image tag in Kubernetes). Your users, settings and favorites are kept.
        </Q>
        <Q q="Update the HDHomeRun firmware">
          Press <Key>Install and reboot</Key> (each HDHomeRun has its own button). That tuner restarts, and every stream from it,
          including on TVs and other apps, stops for about a minute. Your other HDHomeRuns keep playing.
        </Q>
      </div>
    ),
  },
  {
    id: 'trouble',
    title: 'Troubleshooting',
    icon: AlertTriangle,
    keywords: 'error problem not working busy tuners in use refused weak signal no video lock drm copy protected stutter buffering black screen guide missing sound',
    body: (
      <div className="space-y-4">
        <Q q="“All tuners are in use”">
          Every tuner is busy, maybe with a TV, the HDHomeRun app or another program. Stop a stream (✕) and try again. Admins
          can see what each tuner is doing in Settings → HDHomeRun.
        </Q>
        <Q q="“…is only on … and all its tuners are in use”">
          That channel is only on an HDHomeRun whose tuners OTADeck is already using for other channels. Stop one of those
          streams (✕) and try again.
        </Q>
        <Q q="“…can't be reached right now”">
          That channel is only on an HDHomeRun that is switched off or off the network. Other channels still work. It comes back
          by itself a few seconds after the device does.
        </Q>
        <Q q="“The server is busy”">
          The server is already converting as many channels as it is set up for. Pick a lower quality, or a channel someone is
          already watching. An admin can raise <code className="font-mono text-gray-200">MAX_TRANSCODES</code> if the server has
          the power.
        </Q>
        <Q q="“The server is too busy to transcode this channel”">
          The server's processor can't keep up with that channel right now. Choose a lower quality or watch fewer channels at once.
        </Q>
        <Q q="“No audio (AC-4)” on a channel">
          Some ATSC 3.0 (NextGen TV) channels use AC-4 sound, which OTADeck can't play yet. The picture plays, without sound.
          Another app or your TV can play the sound. Those tiles have no sound or mute button, because there is nothing to turn on.
        </Q>
        <Q q="“Stream limit reached”">The household limit is reached. Close a tile, or ask an admin to raise the limit.</Q>
        <Q q="“Couldn't lock onto this channel” / “no video”">
          The signal on that channel is too weak right now. Try again later, or check the antenna.
        </Q>
        <Q q="“Copy-protected (DRM)”">Some cable channels are encrypted, and no third-party app can play them.</Q>
        <Q q="No sound">Tap <Key>Tap to unmute</Key>, or tap the tile you want to hear. Only the highlighted tile plays sound.</Q>
        <Q q="Video stutters or buffers">
          Lower the quality in Settings → <Key>Playback</Key>. With 4 tiles, the server works hardest.
        </Q>
        <Q q="“Reconnecting to OTADeck…”">
          The server can't be reached right now (restarting, or your network dropped). You stay signed in; this page
          reconnects by itself as soon as OTADeck is back.
        </Q>
        <Q q="Guide is empty">The guide comes from SiliconDust over the internet; it needs your server to be online.</Q>
        <Q q="Still stuck?">
          Check the{' '}
          <a className="text-accent hover:underline" href={`${REPO}/issues`} target="_blank" rel="noreferrer">GitHub issues</a>, or
          open a new one.
        </Q>
      </div>
    ),
  },
]

/** Order rule: "Getting started" first, then the rest A-Z by title; admin topics in their own group below. */
function sortTopics(list: Topic[]) {
  return [...list].sort((a, b) => (a.id === 'start' ? -1 : b.id === 'start' ? 1 : a.title.localeCompare(b.title)))
}

function AboutBody() {
  const version = useTv((s) => s.version)
  return (
    <div className="space-y-2">
      <div>
        <Key>OTADeck</Key> <span className="font-mono">{version?.version ?? ''}</span>
        {version?.update_available && version.latest && <span className="ml-2 text-warning">· {version.latest.version} available</span>}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {[
          ['Project on GitHub', REPO],
          ['Release notes', `${REPO}/releases`],
          ['Report a problem', `${REPO}/issues`],
          ['Documentation', `${REPO}#readme`],
        ].map(([label, href]) => (
          <a key={href} className="inline-flex items-center gap-1 text-accent hover:underline" href={href} target="_blank" rel="noreferrer">
            {label} <ExternalLink className="w-3 h-3" />
          </a>
        ))}
      </div>
      <div className="text-xs text-muted">
        MIT licensed. HDHomeRun is a trademark of SiliconDust USA Inc. OTADeck is not affiliated with SiliconDust.
      </div>
    </div>
  )
}

const ABOUT: Topic = { id: 'about', title: 'About', icon: Info, keywords: 'version license github release notes report problem', body: <AboutBody /> }

function useIsDesktop() {
  const query = '(min-width: 768px)'
  const [desktop, setDesktop] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const mq = window.matchMedia(query)
    const on = () => setDesktop(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return desktop
}

/** Help, one topic at a time: a menu on the left with search (on phones a list of topics that opens each as its own
 *  page), each topic at its own address, /help/away. Old /help#away links redirect there. */
export function HelpPage() {
  const user = useAuth((s) => s.user)
  const { topic } = useParams()
  const { hash } = useLocation()
  const [q, setQ] = useState('')
  const desktop = useIsDesktop()

  const all = useMemo(() => sortTopics([...TOPICS, ABOUT].filter((t) => !t.adminOnly || user?.is_admin)), [user])
  const visible = useMemo(() => {
    const s = q.trim().toLowerCase()
    return all.filter((t) => !s || `${t.title} ${t.keywords}`.toLowerCase().includes(s))
  }, [q, all])
  const admin = visible.filter((t) => t.adminOnly)
  const general = visible.filter((t) => !t.adminOnly)
  const current = all.find((t) => t.id === topic)

  if (!topic && hash && all.some((t) => t.id === hash.slice(1))) return <Navigate to={`/help/${hash.slice(1)}`} replace />
  if (!current && (topic || desktop)) return <Navigate to={`/help/${all[0].id}`} replace />

  const search = (
    <div className="relative">
      <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted pointer-events-none" />
      <input
        className="input pl-8"
        type="search"
        aria-label="Search help"
        placeholder={desktop ? 'Search help' : 'Search help, e.g. “pause”, “VLC”'}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
    </div>
  )
  const empty = visible.length === 0 && <div className="text-sm text-muted text-center py-6">Nothing matches “{q}”.</div>

  if (!desktop) {
    if (!current) {
      const group = (title: string, list: Topic[]) =>
        list.length > 0 && (
          <div>
            <div className="px-1 pb-2 text-xs font-semibold uppercase tracking-wider text-muted">{title}</div>
            <div className="card divide-y divide-surface-4 overflow-hidden">
              {list.map((t) => (
                <Link key={t.id} to={`/help/${t.id}`} className="flex items-center gap-3 px-4 py-3 min-h-[56px] active:bg-surface-3">
                  <span className="w-8 h-8 rounded-lg bg-accent/15 text-accent flex items-center justify-center flex-shrink-0">
                    <t.icon className="w-4 h-4" />
                  </span>
                  <span className="flex-1 min-w-0 text-sm font-medium">{t.title}</span>
                  <ChevronRight className="w-4 h-4 text-muted flex-shrink-0" />
                </Link>
              ))}
            </div>
          </div>
        )
      return (
        <div className="h-full overflow-y-auto">
          <div className="p-3 space-y-5 pb-10">
            {search}
            {group('Help', general)}
            {group('Admin', admin)}
            {empty}
          </div>
        </div>
      )
    }
    return (
      <div className="h-full flex flex-col min-h-0">
        <div className="flex-shrink-0 flex items-center gap-1 px-1 h-12 border-b border-surface-4 bg-surface-1">
          <Link to="/help" className="inline-flex items-center gap-0.5 px-2 h-10 text-accent text-sm font-medium">
            <span aria-hidden className="text-2xl leading-none -mt-0.5">‹</span> Help
          </Link>
          <span className="flex-1 text-center text-sm font-semibold leading-tight line-clamp-2 pr-1">{current.title}</span>
        </div>
        <div className="flex-1 min-h-0 overflow-y-auto">
          <div className="p-3 pb-10">
            <div className="card p-4 text-sm leading-relaxed text-gray-300">{current.body}</div>
          </div>
        </div>
      </div>
    )
  }

  const link = (t: Topic) => (
    <NavLink
      key={t.id}
      to={`/help/${t.id}`}
      className={({ isActive }) =>
        `flex items-center gap-2.5 px-3 py-2 rounded-md text-sm transition-colors ${
          isActive ? 'bg-surface-3 text-gray-100 font-medium' : 'text-muted hover:text-gray-100 hover:bg-surface-3/50'
        }`
      }
    >
      <t.icon className="w-4 h-4 flex-shrink-0" />
      {t.title}
    </NavLink>
  )

  return (
    <div className="h-full flex min-h-0">
      <aside className="flex flex-col w-64 flex-shrink-0 border-r border-surface-4 bg-surface-1 p-3 gap-1 overflow-y-auto" aria-label="Help topics">
        <div className="px-3 pt-1 pb-2 text-xs font-semibold uppercase tracking-wider text-muted">Help</div>
        <div className="pb-2">{search}</div>
        {general.map(link)}
        {admin.length > 0 && (
          <>
            <div className="px-3 pt-4 pb-2 text-xs font-semibold uppercase tracking-wider text-muted">Admin</div>
            {admin.map(link)}
          </>
        )}
        {empty}
      </aside>
      <div className="flex-1 min-h-0 overflow-y-auto">
        <div className="max-w-3xl p-3 sm:p-6 pb-10">
          <h1 className="flex items-center gap-2 text-lg font-semibold mb-3">
            {current && <current.icon className="w-5 h-5 text-accent" />} {current?.title}
          </h1>
          <div className="card p-4 text-sm leading-relaxed text-gray-300">{current?.body}</div>
        </div>
      </div>
    </div>
  )
}
