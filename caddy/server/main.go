// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later

// Caddy, as its own release builds it: its command with the standard modules
// and nothing added. It is built here rather than taken from the caddy image
// so its Go and its dependencies can be newer than the release's (go.mod
// says why and how they are chosen).
package main

import (
	caddycmd "github.com/caddyserver/caddy/v2/cmd"

	_ "github.com/caddyserver/caddy/v2/modules/standard"
)

func main() {
	caddycmd.Main()
}
