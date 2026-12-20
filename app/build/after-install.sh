#!/bin/bash

# ---- DearSoft: keep exactly one Copilot auto-skill-loop rule ----------------
# Copilot migrates VS Code prompt files into ~/.copilot/instructions and fails
# at every launch when a same-named copy exists. Existing PCs are repaired at
# install time, without waiting for the app to be opened. Only mv/rename is
# used, so files keep their owner and nothing is created as root.
repair_copilot_prompt() {
  home="$1"
  canonical="$home/.copilot/instructions/dearsoft-auto-skill-loop.instructions.md"
  for base in "$home/.config/Code/User" "$home/.config/Code - Insiders/User" "$home/.config/VSCodium/User" "$home/.config/Cursor/User"; do
    [ -d "$base" ] || continue
    for file in "$base/prompts/dearsoft-auto-skill-loop.instructions.md" "$base"/profiles/*/prompts/dearsoft-auto-skill-loop.instructions.md; do
      [ -f "$file" ] || continue
      if ! grep -q "DearSoft Auto-Skill-Loop" "$file" 2>/dev/null; then
        continue
      fi
      if [ -d "$home/.copilot" ] && [ ! -f "$canonical" ]; then
        mkdir -p "$home/.copilot/instructions" 2>/dev/null || true
        if mv -f "$file" "$canonical" 2>/dev/null; then
          echo "DearSoft: adopted the auto-skill-loop rule into $home/.copilot/instructions"
        fi
      else
        target="$file.retired.bak"
        index=1
        while [ -e "$target" ]; do
          target="$file.retired-$index.bak"
          index=$((index + 1))
        done
        if mv -f "$file" "$target" 2>/dev/null; then
          echo "DearSoft: retired duplicate prompt $file"
        fi
      fi
    done
  done
}

repair_all_homes() {
  homes_root=/home
  if [ -n "$DEARSOFT_REPAIR_ROOT" ]; then
    homes_root="$DEARSOFT_REPAIR_ROOT"
  fi
  for home in "$homes_root"/*; do
    [ -d "$home" ] || continue
    repair_copilot_prompt "$home"
  done
}

if [ -n "$DEARSOFT_REPAIR_ONLY" ]; then
  repair_all_homes
  exit 0
fi

#!/bin/bash

if type update-alternatives >/dev/null 2>&1; then
    # Remove previous link if it doesn't use update-alternatives
    if [ -L '/usr/bin/${executable}' -a -e '/usr/bin/${executable}' -a "`readlink '/usr/bin/${executable}'`" != '/etc/alternatives/${executable}' ]; then
        rm -f '/usr/bin/${executable}'
    fi
    update-alternatives --install '/usr/bin/${executable}' '${executable}' '/opt/${sanitizedProductName}/${executable}' 100 || ln -sf '/opt/${sanitizedProductName}/${executable}' '/usr/bin/${executable}'
else
    ln -sf '/opt/${sanitizedProductName}/${executable}' '/usr/bin/${executable}'
fi

# Check if user namespaces are supported by the kernel and working with a quick test:
if ! { [[ -L /proc/self/ns/user ]] && unshare --user true; }; then
    # Use SUID chrome-sandbox only on systems without user namespaces:
    chmod 4755 '/opt/${sanitizedProductName}/chrome-sandbox' || true
else
    chmod 0755 '/opt/${sanitizedProductName}/chrome-sandbox' || true
fi

if hash update-mime-database 2>/dev/null; then
    update-mime-database /usr/share/mime || true
fi

if hash update-desktop-database 2>/dev/null; then
    update-desktop-database /usr/share/applications || true
fi

# Install apparmor profile. (Ubuntu 24+)
# First check if the version of AppArmor running on the device supports our profile.
# This is in order to keep backwards compatibility with Ubuntu 22.04 which does not support abi/4.0.
# In that case, we just skip installing the profile since the app runs fine without it on 22.04.
#
# Those apparmor_parser flags are akin to performing a dry run of loading a profile.
# https://wiki.debian.org/AppArmor/HowToUse#Dumping_profiles
#
# Unfortunately, at the moment AppArmor doesn't have a good story for backwards compatibility.
# https://askubuntu.com/questions/1517272/writing-a-backwards-compatible-apparmor-profile
if apparmor_status --enabled > /dev/null 2>&1; then
  APPARMOR_PROFILE_SOURCE='/opt/${sanitizedProductName}/resources/apparmor-profile'
  APPARMOR_PROFILE_TARGET='/etc/apparmor.d/${executable}'
  if apparmor_parser --skip-kernel-load --debug "$APPARMOR_PROFILE_SOURCE" > /dev/null 2>&1; then
    cp -f "$APPARMOR_PROFILE_SOURCE" "$APPARMOR_PROFILE_TARGET"

    # Updating the current AppArmor profile is not possible and probably not meaningful in a chroot'ed environment.
    # Use cases are for example environments where images for clients are maintained.
    # There, AppArmor might correctly be installed, but live updating makes no sense.
    if ! { [ -x '/usr/bin/ischroot' ] && /usr/bin/ischroot; } && hash apparmor_parser 2>/dev/null; then
      # Extra flags taken from dh_apparmor:
      # > By using '-W -T' we ensure that any abstraction updates are also pulled in.
      # https://wiki.debian.org/AppArmor/Contribute/FirstTimeProfileImport
      apparmor_parser --replace --write-cache --skip-read-cache "$APPARMOR_PROFILE_TARGET"
    fi
  else
    echo "Skipping the installation of the AppArmor profile as this version of AppArmor does not seem to support the bundled profile"
  fi
fi


repair_all_homes

mkdir -p /etc/xdg/autostart 2>/dev/null || true
cat > /etc/xdg/autostart/dearsoft-skillswitch.desktop <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=DearSoft Skill Switch
Comment=Keep DearSoft zero-token skills active across all AI apps on startup
Exec="/opt/${sanitizedProductName}/${executable}" --hidden
Icon=${executable}
StartupNotify=false
Terminal=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
EOF
chmod 0644 /etc/xdg/autostart/dearsoft-skillswitch.desktop 2>/dev/null || true

# M6i: register deep-link URL schemes in the desktop entry + system defaults
register_deep_link_schemes() {
  desktop_file=""
  for candidate in "/usr/share/applications/$executable.desktop" "/usr/share/applications/dearsoft-skillswitch.desktop"; do
    if [ -f "$candidate" ]; then
      desktop_file="$candidate"
      break
    fi
  done
  [ -n "$desktop_file" ] || desktop_file="/usr/share/applications/dearsoft-skillswitch.desktop"
  if [ -f "$desktop_file" ]; then
    if grep -q '^MimeType=' "$desktop_file" 2>/dev/null; then
      for mime in x-scheme-handler/ccswitch x-scheme-handler/dearsoft-skillswitch; do
        if ! grep -q "$mime" "$desktop_file" 2>/dev/null; then
          sed -i "s|^MimeType=.*|&;$mime|" "$desktop_file" 2>/dev/null || true
        fi
      done
    else
      printf 'MimeType=x-scheme-handler/ccswitch;x-scheme-handler/dearsoft-skillswitch;\n' >> "$desktop_file"
    fi
    desktop_base="$(basename "$desktop_file")"
    mkdir -p /etc/xdg 2>/dev/null || true
    mimeapps="/etc/xdg/mimeapps.list"
    touch "$mimeapps" 2>/dev/null || true
    if ! grep -q '^\[Default Applications\]' "$mimeapps" 2>/dev/null; then
      printf '[Default Applications]\n' >> "$mimeapps"
    fi
    for mime in x-scheme-handler/ccswitch x-scheme-handler/dearsoft-skillswitch; do
      if ! grep -q "^$mime=" "$mimeapps" 2>/dev/null; then
        printf '%s=%s\n' "$mime" "$desktop_base" >> "$mimeapps"
      fi
    done
  fi
  if hash update-desktop-database 2>/dev/null; then
    update-desktop-database /usr/share/applications || true
  fi
}
register_deep_link_schemes

exit 0
