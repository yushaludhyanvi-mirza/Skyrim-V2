#!/usr/bin/env python3
"""Add mouse + keyboard support to Skyrim_Android. Run from the repo root.
All edits are checked first; if any anchor is missing, nothing is written."""
import sys

files = {}

def load(path):
    if path not in files:
        with open(path, encoding="utf-8") as f:
            files[path] = f.read()
    return files[path]

def sub(path, old, new):
    s = load(path)
    if s.count(old) != 1:
        sys.exit(f"{path}: expected exactly one match for {old!r}, found {s.count(old)}. Nothing changed.")
    files[path] = s.replace(old, new)

D, P, I = "runtime/dinput.c", "runtime/platform_sdl.c", "runtime/input.c"

if "dinput_mouse_event" in load(D):
    sys.exit("Already patched.")

QUEUE = r"""/* Mouse events accumulate here; GetDeviceState/Data drain them. */
#define MQ 256
static SDL_SpinLock g_mlock;
static int32_t g_mdx, g_mdy, g_mdz;
static uint8_t g_mbtn[8];
static struct { uint32_t ofs; int32_t data; uint32_t ts; } g_mq[MQ];
static unsigned g_mq_head, g_mq_tail;

static void mq_push(uint32_t ofs, int32_t data) {
    unsigned next = (g_mq_head + 1) % MQ;
    if (next == g_mq_tail) g_mq_tail = (g_mq_tail + 1) % MQ; /* drop oldest */
    g_mq[g_mq_head].ofs = ofs;
    g_mq[g_mq_head].data = data;
    g_mq[g_mq_head].ts = SDL_GetTicks();
    g_mq_head = next;
}
static int di_button(Uint8 b) {
    switch (b) {
    case SDL_BUTTON_LEFT: return 0;
    case SDL_BUTTON_RIGHT: return 1;
    case SDL_BUTTON_MIDDLE: return 2;
    case SDL_BUTTON_X1: return 3;
    case SDL_BUTTON_X2: return 4;
    }
    return -1;
}
void dinput_mouse_event(const SDL_Event *e) {
    SDL_AtomicLock(&g_mlock);
    if (e->type == SDL_MOUSEMOTION) {
        g_mdx += e->motion.xrel; g_mdy += e->motion.yrel;
        if (e->motion.xrel) mq_push(0, e->motion.xrel);
        if (e->motion.yrel) mq_push(4, e->motion.yrel);
    } else if (e->type == SDL_MOUSEBUTTONDOWN || e->type == SDL_MOUSEBUTTONUP) {
        int b = di_button(e->button.button);
        if (b >= 0) {
            g_mbtn[b] = e->type == SDL_MOUSEBUTTONDOWN ? 0x80 : 0;
            mq_push(12 + b, g_mbtn[b]);
        }
    } else if (e->type == SDL_MOUSEWHEEL) {
        int z = e->wheel.y * 120;
        if (e->wheel.direction == SDL_MOUSEWHEEL_FLIPPED) z = -z;
        g_mdz += z;
        if (z) mq_push(8, z);
    }
    SDL_AtomicUnlock(&g_mlock);
}

"""
sub(D, "SHIM(dev_GetDeviceState) {", QUEUE + "SHIM(dev_GetDeviceState) {")

# GetDeviceState: replace the old mouse branch
s = load(D)
a = s.find("    } else {\n        int x, y;")
b = s.find("    RET(0, 3);\n}\n/* Buffered input")
if a < 0 or b < a:
    sys.exit(f"{D}: mouse block not found. Nothing changed.")
files[D] = s[:a] + """    } else {
        SDL_AtomicLock(&g_mlock);
        M32(p) = (uint32_t)g_mdx;
        M32(p + 4) = (uint32_t)g_mdy;
        M32(p + 8) = (uint32_t)g_mdz;
        g_mdx = g_mdy = g_mdz = 0;
        for (int i = 0; i < 8 && 12 + (uint32_t)i < n; i++) M8(p + 12 + i) = g_mbtn[i];
        SDL_AtomicUnlock(&g_mlock);
    }
""" + s[b:]

# GetDeviceData: buffered mouse
sub(D, "    if (pn) M32(pn) = n;\n    RET(0, 5);", """    if (d->kind == DEV_MOUSE) {
        SDL_AtomicLock(&g_mlock);
        unsigned t = g_mq_tail;
        while (n < cap && t != g_mq_head) {
            if (buf) {
                uint32_t e = buf + n * sz;
                memset(MEM + e, 0, sz);
                M32(e) = g_mq[t].ofs;
                M32(e + 4) = (uint32_t)g_mq[t].data;
                M32(e + 8) = g_mq[t].ts;
                M32(e + 12) = ++d->seq;
            }
            t = (t + 1) % MQ;
            n++;
        }
        if (!(flags & 1)) g_mq_tail = t; /* PEEK leaves the queue */
        SDL_AtomicUnlock(&g_mlock);
    }
    if (pn) M32(pn) = n;
    RET(0, 5);""")

# Report 5 mouse buttons, map Caps Lock
sub(D, "DEV_KEYBOARD ? 128 : 3;", "DEV_KEYBOARD ? 128 : 5;")
sub(D, "    case SDL_SCANCODE_LCTRL: return 0x1D;",
       "    case SDL_SCANCODE_CAPSLOCK: return 0x3A;\n    case SDL_SCANCODE_LCTRL: return 0x1D;")

# Stop Android turning mouse clicks into fake touches
sub(P, '    SDL_SetHint(SDL_HINT_TOUCH_MOUSE_EVENTS, "0");\n',
       '    SDL_SetHint(SDL_HINT_TOUCH_MOUSE_EVENTS, "0");\n    SDL_SetHint(SDL_HINT_MOUSE_TOUCH_EVENTS, "0");\n')

sub(P, "static int g_frames;\n", """static int g_frames;
static int g_mnk_on;  /* last used: 1 = mouse/keyboard, 0 = pad/touch */
static void use_mnk(int on) {
    if (g_mnk_on == on) return;
    g_mnk_on = on;
    if (SDL_SetRelativeMouseMode(on ? SDL_TRUE : SDL_FALSE) != 0)
        LOG("mouse capture failed: %s", SDL_GetError());
    extern void input_set_mnk(int);
    input_set_mnk(on);
    LOG("input mode: %s", on ? "mouse+keyboard" : "pad/touch");
}
""")

sub(P, "        if (text_event(&e)) continue;\n", """        if (text_event(&e)) continue;
        if (e.type == SDL_FINGERDOWN || e.type == SDL_CONTROLLERBUTTONDOWN)
            use_mnk(0);
        if (e.type == SDL_KEYDOWN) {
            SDL_Scancode k = e.key.keysym.scancode;  /* not Back or volume keys */
            if ((k >= SDL_SCANCODE_A && k <= SDL_SCANCODE_UP) ||
                (k >= SDL_SCANCODE_LCTRL && k <= SDL_SCANCODE_RALT))
                use_mnk(1);
        }
        if (e.type == SDL_WINDOWEVENT && e.window.event == SDL_WINDOWEVENT_FOCUS_GAINED && g_mnk_on) {
            SDL_SetRelativeMouseMode(SDL_FALSE);
            SDL_SetRelativeMouseMode(SDL_TRUE);
        }
        if (e.type == SDL_MOUSEMOTION || e.type == SDL_MOUSEBUTTONDOWN ||
            e.type == SDL_MOUSEBUTTONUP || e.type == SDL_MOUSEWHEEL) {
            Uint32 which = e.type == SDL_MOUSEMOTION ? e.motion.which
                         : e.type == SDL_MOUSEWHEEL ? e.wheel.which : e.button.which;
            if (which != SDL_TOUCH_MOUSEID) {
                use_mnk(1);
                extern void dinput_mouse_event(const SDL_Event *e);
                dinput_mouse_event(&e);
            }
            continue;
        }
""")

# Gamepad mode only while a pad or touch is in use
sub(P, "    M8(0x12C3650) = 1;\n", "    M8(0x12C3650) = !g_mnk_on;\n")

# Disable keyboard -> virtual pad once a mouse is in use, releasing held keys
sub(I, "void input_set_nintendo(int on)", """static int g_mnk;
void input_set_mnk(int on) {
    g_mnk = on;
    g_virt.buttons = 0;
    g_virt.lx = g_virt.ly = 0;
    g_packet++;
}

void input_set_nintendo(int on)""")
sub(I, "    case SDL_KEYUP:\n", "    case SDL_KEYUP:\n        if (g_mnk) break;\n")

for path, text in files.items():
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
print("Patched:", ", ".join(files))
