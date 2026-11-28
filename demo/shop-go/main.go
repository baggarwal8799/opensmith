// OpenSmith demo shop, Go edition.
//
// This app has no Flagsmith SDK. It reads every flag through the OpenFeature
// Go SDK and the official OFREP provider, pointed at OpenSmith.
//
//	GET  /?user=<id>&country=<cc>   the shop page
//	GET  /api/flags?user=&country=  the evaluated flags as JSON (used by the traffic script)
//	POST /buy?user=<id>             records a "purchase" conversion through OpenSmith
//	GET  /health                    liveness
package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"html"
	"log"
	"math"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"time"
	"unicode/utf8"

	"github.com/open-feature/go-sdk-contrib/providers/ofrep"
	"github.com/open-feature/go-sdk/openfeature"
)

const language = "Go"

var (
	opensmithURL = env("OPENSMITH_URL", "http://localhost:8080")
	clientKey    = env("FLAGSMITH_CLIENT_KEY", "")
	port         = env("PORT", "3003")
	template     string
	flags        *openfeature.Client
	placeholder  = regexp.MustCompile(`{{([A-Z_]+)}}`)
	hexColor     = regexp.MustCompile(`^#[0-9a-fA-F]{3,8}$`)
)

func env(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}

// shopFlags is every flag the shop reads, with the values it got.
type shopFlags struct {
	Language        string         `json:"language"`
	User            string         `json:"user"`
	CheckoutCta     string         `json:"checkoutCta"`
	Variant         string         `json:"variant"`
	InExperiment    bool           `json:"inExperiment"`
	FreeShipping    bool           `json:"freeShipping"`
	DiscountPercent float64        `json:"discountPercent"`
	UI              map[string]any `json:"ui"`
	Notice          string         `json:"notice"`
	LegacySearch    bool           `json:"legacySearch"`
}

// readFlags uses standard OpenFeature calls, each with a code default.
func readFlags(ctx context.Context, user, country string) shopFlags {
	evalCtx := openfeature.NewEvaluationContext(user, map[string]any{"country": country})
	cta, _ := flags.StringValueDetails(ctx, "checkout_cta", "blue", evalCtx)
	inExperiment, _ := cta.FlagMetadata["inExperiment"].(bool)
	free, _ := flags.BooleanValue(ctx, "free_shipping_banner", false, evalCtx)
	// FloatValue reads whole and decimal numbers alike, as the Node.js and browser shops do.
	discount, _ := flags.FloatValue(ctx, "discount_percent", 0, evalCtx)
	notice, _ := flags.StringValue(ctx, "maintenance_notice", "", evalCtx)
	legacy, _ := flags.BooleanValue(ctx, "legacy_search", false, evalCtx)
	uiDefault := map[string]any{"accent": "#111827", "showReviews": false, "maxItems": 4}
	uiValue, _ := flags.ObjectValue(ctx, "ui_config", uiDefault, evalCtx)
	ui, ok := uiValue.(map[string]any)
	if !ok {
		ui = uiDefault
	}
	return shopFlags{
		Language: language, User: user, CheckoutCta: cta.Value, Variant: cta.Variant,
		InExperiment: inExperiment, FreeShipping: free, DiscountPercent: discount,
		UI: ui, Notice: notice, LegacySearch: legacy,
	}
}

// trackPurchase sends the conversion to OpenSmith's /track extension (OFREP has no tracking endpoint).
func trackPurchase(user string, amount float64) bool {
	body, _ := json.Marshal(map[string]any{"event": "purchase", "targetingKey": user, "value": amount})
	request, _ := http.NewRequest(http.MethodPost, opensmithURL+"/opensmith/v1/track", bytes.NewReader(body))
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("Authorization", "Bearer "+clientKey)
	response, err := (&http.Client{Timeout: 5 * time.Second}).Do(request)
	if err != nil {
		log.Printf("track failed: %v", err)
		return false
	}
	defer response.Body.Close()
	return response.StatusCode == http.StatusAccepted
}

func page(user, country string, f shopFlags, message string) string {
	price := 49.0
	// Whole cents, half-cent rounded up, the same formula in every shop.
	off := math.Min(100, math.Max(0, f.DiscountPercent)) // a discount outside 0-100% from remote config is clamped
	cents := int64(math.Floor(price*100*(100-off)/100 + 0.5))
	final := fmt.Sprintf("%d.%02d", cents/100, cents%100)
	e := html.EscapeString
	// The accent goes inside a <style> block, where HTML escaping does not help: accept only a hex colour.
	accent, _ := f.UI["accent"].(string)
	if !hexColor.MatchString(accent) {
		accent = "#111827"
	}
	button := "#2563eb"
	if f.CheckoutCta == "green" {
		button = "#16a34a"
	}
	when := func(ok bool, text string) string {
		if ok {
			return text
		}
		return ""
	}
	variant, noticeValue, countryText := f.Variant, f.Notice, country
	if variant == "" {
		variant = "-"
	}
	if noticeValue == "" {
		noticeValue = "(code default: empty)"
	}
	if countryText == "" {
		countryText = "-"
	}
	values := map[string]string{
		"LANGUAGE":      language,
		"ACCENT":        accent,
		"BUTTON":        button,
		"BANNER":        when(f.FreeShipping, `<div class="banner">Free shipping on every order today</div>`),
		"NOTICE":        when(f.Notice != "", `<div class="notice">`+e(f.Notice)+`</div>`),
		"PRICE":         "$" + final,
		"WAS":           when(f.DiscountPercent != 0, fmt.Sprintf(`<span class="was">$%.2f</span>`, price)),
		"DISCOUNT_LINE": when(f.DiscountPercent != 0, fmt.Sprintf("<div>%g%% off for you</div>", f.DiscountPercent)),
		"BUY_ACTION":    "/buy?user=" + url.QueryEscape(user) + "&country=" + url.QueryEscape(country),
		"MESSAGE":       when(message != "", `<div class="msg">`+e(message)+`</div>`),
		"USER":          e(user),
		"COUNTRY":       e(countryText),
		"CTA":           e(f.CheckoutCta),
		"VARIANT":       e(variant),
		"IN_EXPERIMENT": when(f.InExperiment, ", in experiment"),
		"FREE_SHIPPING": fmt.Sprintf("%t", f.FreeShipping),
		"DISCOUNT":      fmt.Sprintf("%g", f.DiscountPercent),
		"UI":            "accent " + accent, // only the field the shop uses
		"NOTICE_VALUE":  e(noticeValue),
	}
	return placeholder.ReplaceAllStringFunc(template, func(match string) string {
		return values[placeholder.FindStringSubmatch(match)[1]]
	})
}

func visitor(r *http.Request) (string, string) {
	user := r.URL.Query().Get("user")
	if user == "" {
		if cookie, err := r.Cookie("shop_user"); err == nil {
			// Anything malformed (bad escape or bad UTF-8) means a new visitor, as in the other shops.
			if decoded, err := url.PathUnescape(cookie.Value); err == nil && utf8.ValidString(decoded) {
				user = decoded
			}
		}
	}
	if user == "" {
		random := make([]byte, 4)
		_, _ = rand.Read(random)
		user = "visitor-" + hex.EncodeToString(random)
	}
	return user, r.URL.Query().Get("country")
}

func setUser(w http.ResponseWriter, user string) {
	// PathEscape (space as %20, not +) so the Node, Python and Go shops decode the shared cookie alike.
	http.SetCookie(w, &http.Cookie{Name: "shop_user", Value: url.PathEscape(user), Path: "/", SameSite: http.SameSiteLaxMode})
}

func main() {
	templatePath := env("PAGE_TEMPLATE", "../shared/page.html")
	raw, err := os.ReadFile(templatePath)
	if err != nil {
		log.Fatalf("cannot read page template %s: %v", templatePath, err)
	}
	template = string(raw)

	// Point OpenFeature at OpenSmith. The Flagsmith client-side key goes in the standard Bearer header.
	provider := ofrep.NewProvider(opensmithURL, ofrep.WithBearerToken(clientKey))
	if err := openfeature.SetProviderAndWait(provider); err != nil {
		log.Fatalf("OpenFeature provider failed: %v", err)
	}
	flags = openfeature.NewClient("shop-go")

	http.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status":"ok","language":"Go"}`))
	})
	http.HandleFunc("/api/flags", func(w http.ResponseWriter, r *http.Request) {
		user, country := visitor(r)
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(readFlags(r.Context(), user, country))
	})
	http.HandleFunc("/buy", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.NotFound(w, r)
			return
		}
		user, country := visitor(r)
		message := "Not recorded"
		if trackPurchase(user, 49) {
			message = "Thanks! Your purchase was recorded for the experiment."
		}
		setUser(w, user)
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		_, _ = w.Write([]byte(page(user, country, readFlags(r.Context(), user, country), message)))
	})
	http.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			http.NotFound(w, r)
			return
		}
		user, country := visitor(r)
		setUser(w, user)
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		_, _ = w.Write([]byte(page(user, country, readFlags(r.Context(), user, country), "")))
	})

	log.Printf("shop-go on :%s, flags from %s", port, opensmithURL)
	log.Fatal(http.ListenAndServe(":"+port, nil))
}
