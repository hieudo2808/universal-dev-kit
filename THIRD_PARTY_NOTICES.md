# Third-party source notices

The archives in `vendor/` are unmodified source snapshots from the upstream
repositories at the commits recorded in [sources.lock.json](sources.lock.json).
Each archive includes its upstream root license. The checksum in the lockfile
identifies the exact archived bytes.

| Archive | Upstream | Root license and copyright |
| --- | --- | --- |
| `superpowers.zip` | [obra/superpowers](https://github.com/obra/superpowers/blob/22f0b463e7a5e579904dd6211a520321035526f7/LICENSE) | MIT, copyright © 2025 Jesse Vincent |
| `matt-pocock.zip` | [mattpocock/skills](https://github.com/mattpocock/skills/blob/bbadaa631c37af594e5a05c9cefacd9956136b18/LICENSE) | MIT, copyright © 2026 Matt Pocock |
| `openspec.zip` | [Fission-AI/OpenSpec](https://github.com/Fission-AI/OpenSpec/blob/dff0188f8bfb526cd19390331fc3dfb10381fb88/LICENSE) | MIT, copyright © 2025 FISSION AI INC |
| `spec-kit.zip` | [github/spec-kit](https://github.com/github/spec-kit/blob/f2010547121b3351e4923fe467205079e4593a32/LICENSE) | MIT, copyright GitHub, Inc. |
| `gsd.zip` | [open-gsd/gsd-core](https://github.com/open-gsd/gsd-core/blob/7356d81d7de96c80e968f471279a47b4c5ff3642/LICENSE) | MIT, copyright © 2026 Open GSD |
| `bmad-game-dev.zip` | [bmad-code-org/bmad-module-game-dev-studio](https://github.com/bmad-code-org/bmad-module-game-dev-studio/blob/ff8870955203e1665f4bf75a64049078e6d4080c/LICENSE) | MIT, copyright © 2026 BMad Code, LLC |
| `ponytail.zip` | [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail/blob/ebd8654c2c627f721eb8f9c0d1bd4090a29f9e10/LICENSE) | MIT, copyright © 2026 DietrichGebert |
| `skillrouter.zip` | [404kidwiz/skillrouter](https://github.com/404kidwiz/skillrouter/blob/b6371edd30335b23823c46199e5afecede5baaa6/LICENSE) | MIT, copyright © 2026 404kidwiz |
| `bmad-method.zip` | [bmad-code-org/BMAD-METHOD 6.12.4](https://github.com/bmad-code-org/BMAD-METHOD/blob/bab9082c3e884e0d72c759bcd1a6d90bcc01be84/LICENSE) | MIT, copyright © 2025 BMad Code, LLC and contributors acknowledged in the archive |

GSD's bundled parsers retain their original notices under
`gsd-core/bin/lib/vendor/` inside the archive. That directory contains separate
ISC, MIT and Blue Oak notices, including the upstream tap-parser metadata and
license-text discrepancy. The standalone license copies for GSD's
[js-yaml 4.3.2](vendor/licenses/gsd-js-yaml-4.3.2.txt) and
[RE2JS 2.8.7](vendor/licenses/gsd-re2js-2.8.7.txt) builds accompany the archive.

The Spec Kit extension scaffold includes a separate template license. The BMad
archives preserve their upstream trademark notices. Those notices do not grant
permission to use the BMad trademarks.

[sirinsoftware/ai-dev-kit](https://github.com/sirinsoftware/ai-dev-kit/tree/39c24f2)
served as an architectural reference. Its source is absent from this bundle.

Source archives include upstream code, documentation and assets. Upstream
installers and dependencies remain subject to their own licenses and setup
requirements.
