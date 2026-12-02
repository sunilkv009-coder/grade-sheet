"""Vulkan descriptor limit: keeps Unreal from crashing with
    "Assertion failed: ResourceIndex < State.MaxDescriptorCount ...
     You need to grow the resource array size for [VK_DESCRIPTOR_TYPE_UNIFORM_TEXEL_BUFFER]!"

Heavy car scenes (many Nanite meshes, materials, high-resolution screenshots) run out of Unreal's bindless slots for
uniform texel buffers (64 x 1024 by default). The limit is a read-only console variable, so it can only be set
before Unreal starts: this writes it into the user's own editor config (Saved/Config/WindowsEditor/Engine.ini,
[SystemSettings]), never into the project's Config folder. It takes effect the next time Unreal starts.
"""
import os
import unreal

LIMITS = {"r.Vulkan.Bindless.MaxResourceUniformTexelBufferCount": 256 * 1024}


def _ini():
    base = unreal.Paths.convert_relative_path_to_full(unreal.Paths.generated_config_dir())
    return os.path.join(base, "WindowsEditor", "Engine.ini")


def current(name):
    try:
        return int(unreal.SystemLibrary.get_console_variable_int_value(name))
    except Exception:
        return 0


def ensure():
    """Write any missing or too-small limit into the user's Engine.ini. Returns (written, active):
    written = names written now (restart needed), active = True when the running Unreal already has them."""
    active = all(current(n) >= v for n, v in LIMITS.items())
    path = _ini()
    try:
        text = open(path, encoding="utf-8-sig").read() if os.path.exists(path) else ""
    except Exception:
        return [], active
    lines = text.splitlines()
    written = []
    for name, value in LIMITS.items():
        have = None
        for i, ln in enumerate(lines):
            if ln.strip().lower().startswith(name.lower() + "="):
                try:
                    have = int(ln.split("=", 1)[1].strip())
                except ValueError:
                    have = -1
                if have < value:
                    lines[i] = "%s=%d" % (name, value)
                    written.append(name)
                break
        if have is None:
            sec = next((i for i, ln in enumerate(lines) if ln.strip().lower() == "[systemsettings]"), None)
            if sec is None:
                if lines and lines[-1].strip():
                    lines.append("")
                lines += ["[SystemSettings]", "%s=%d" % (name, value)]
            else:
                lines.insert(sec + 1, "%s=%d" % (name, value))
            written.append(name)
    if written:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except Exception as e:
            unreal.log_warning("Grade Sheet: could not write the Vulkan limit to %s: %s" % (path, e))
            return [], active
        unreal.log_warning("Grade Sheet: raised %s in %s; restart Unreal once for it to take effect"
                           % (", ".join(written), path))
    return written, active
