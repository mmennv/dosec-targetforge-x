// SPDX-License-Identifier: AGPL-3.0-only
package main

import (
	"io"
	"net/http"
	"strings"
	"testing"
)

type stub func(*http.Request) (*http.Response, error)

func (s stub) RoundTrip(r *http.Request) (*http.Response, error) { return s(r) }

func TestOnePublicPage(t *testing.T) {
	for _, status := range []int{200, 302, 401, 403, 404, 429, 500} {
		calls := 0
		p := &onePage{handle: "lab19", transport: stub(func(r *http.Request) (*http.Response, error) {
			calls++
			if r.UserAgent() != identity || len(r.Header) != 2 || r.Host != "x.com" {
				t.Fatal("unexpected headers")
			}
			return &http.Response{StatusCode: status, Header: http.Header{"Location": []string{"https://invalid.example/"}}, Body: io.NopCloser(strings.NewReader("page"))}, nil
		})}
		for _, path := range []string{"different", "lab19?more=1", "lab19/extra"} {
			r, _ := http.NewRequest("GET", "https://x.com/"+path, nil)
			if _, err := p.RoundTrip(r); err == nil {
				t.Fatal("unexpected path accepted")
			}
		}
		r, _ := http.NewRequest("GET", "https://x.com/lab19", nil)
		r.Header.Set("X-Untrusted", "test")
		resp, err := p.RoundTrip(r)
		if status == 302 {
			if err == nil || resp != nil {
				t.Fatal("redirect")
			}
		} else if err != nil || resp.StatusCode != status {
			t.Fatal(status)
		} else if status >= 400 && (resp.Body != http.NoBody || len(resp.Header) != 0) {
			t.Fatal("error body or headers escaped guard")
		}
		if _, err := p.RoundTrip(r); err == nil || calls != 1 {
			t.Fatal("second attempt")
		}
	}
}
