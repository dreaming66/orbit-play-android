# Third-party notices

- Launcher installer code is adapted from
  Orbit Store, GPL-3.0-or-later. Original project:
  <https://github.com/saawant12/orbit-store-ps5>.
- ELF validation is adapted from PS5 AI CLI, GPL-3.0-or-later:
  <https://github.com/saawant12/ps5-ai-cli>.
- Registry layouts and native pairing API references: John Törnblom's
  [OffAct](https://github.com/ps5-payload-dev/offact) and
  [LinkDev](https://github.com/ps5-payload-dev/linkdev), GPL-3.0-or-later;
  [ActRemoteLink](https://github.com/francoataffarel/ActRemoteLink), GPL-3.0-or-later.
  No templates or data files from these projects are included. The transaction,
  backup and recovery implementation is Orbit Play code; it does not reproduce
  the reference agent's writes to unrelated account slots.
- The external [PS5 Payload SDK](https://github.com/ps5-payload-dev/sdk) v0.43 is
  required to build; it is not vendored into this repository.
- The helper includes Orbit Link's engine for play away from home
  ([`../link`](../link), GPL-3.0-or-later) and the Rust standard library and
  crates it is built from, each under its own licence; they are listed in
  [`../link/THIRD_PARTY_NOTICES.md`](../link/THIRD_PARTY_NOTICES.md).

- The console page embeds Pixelify Sans, Copyright 2021 The Pixelify Sans Project
  Authors, under the SIL Open Font License 1.1. The font and full licence are in
  [assets/fonts](../assets/fonts/OFL.txt). Source:
  <https://github.com/google/fonts/tree/main/ofl/pixelifysans>.

The console icon and page use Orbit Play's shared pixel Orbit O and Bit Press
artwork, generated from the approved original designs. Sony firmware, account
credentials, device keys, and proprietary system modules are not included.
