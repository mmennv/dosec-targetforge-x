// SPDX-License-Identifier: AGPL-3.0-only
// TargetForge change, 2026-12-18. Restrict the separately built x-cli transport.
// This file is added only to the external command during the optional build.
package main

import (
	"bytes"
	"errors"
	"io"
	"net/http"
	"os"
	"regexp"
	"sync/atomic"
)

const identity = "TargetForge-x-cli/0.5.0-guard2"
const maxPage = 8 << 20

type onePage struct {
	handle    string
	used      atomic.Bool
	transport http.RoundTripper
}

func (p *onePage) RoundTrip(r *http.Request) (*http.Response, error) {
	if !regexp.MustCompile("^[a-z0-9_]{1,15}$").MatchString(p.handle) ||
		r.Method != http.MethodGet || r.URL.String() != "https://x.com/"+p.handle ||
		r.Body != nil || p.used.Swap(true) {
		return nil, errors.New("outside approved public page")
	}
	// Replace browser headers. Never forward upstream credentials or client hints.
	req, err := http.NewRequestWithContext(r.Context(), http.MethodGet, r.URL.String(), nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("User-Agent", identity)
	req.Header.Set("Accept", "text/html")
	resp, err := p.transport.RoundTrip(req)
	if err != nil {
		return nil, err
	}
	// Never let http.Client follow a redirect or process a challenge as data.
	defer resp.Body.Close()
	// Preserve the status for rate-limit and access diagnostics. Never pass an error page to the parser.
	if resp.StatusCode >= 400 && resp.StatusCode <= 599 {
		return &http.Response{StatusCode: resp.StatusCode, Header: make(http.Header), Body: http.NoBody, Request: req}, nil
	}
	if resp.StatusCode != http.StatusOK || resp.Header.Get("Content-Encoding") != "" {
		return nil, errors.New("public page unavailable")
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxPage+1))
	if err != nil || len(body) > maxPage {
		return nil, errors.New("public page incomplete or oversized")
	}
	resp.Body = io.NopCloser(bytes.NewReader(body))
	return resp, nil
}

func init() {
	protocols := new(http.Protocols)
	protocols.SetHTTP1(true)
	http.DefaultTransport = &onePage{
		handle: os.Getenv("TF_PUBLIC_HANDLE"),
		transport: &http.Transport{DisableKeepAlives: true, DisableCompression: true,
			MaxResponseHeaderBytes: 65536, Protocols: protocols},
	}
}
