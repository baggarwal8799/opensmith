// OpenSmith demo shop, .NET edition.
//
// Flagsmith's .NET SDK reads flags but does not send experiment events, so on its own
// a .NET app cannot take part in a Flagsmith A/B test. This shop has no Flagsmith SDK:
// it reads every flag through the OpenFeature .NET SDK and the official OFREP provider,
// pointed at OpenSmith, which records the experiment exposures for it.
//
//   GET  /?user=<id>&country=<cc>   the shop page
//   GET  /api/flags?user=&country=  the evaluated flags as JSON (used by the traffic script)
//   POST /buy?user=<id>             records a "purchase" conversion through OpenSmith
//   GET  /health                    liveness

using System.Globalization;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using OpenFeature;
using OpenFeature.Model;
using OpenFeature.Providers.Ofrep;
using OpenFeature.Providers.Ofrep.Configuration;

const string Language = ".NET";
var opensmithUrl = Environment.GetEnvironmentVariable("OPENSMITH_URL") is { Length: > 0 } url ? url : "http://localhost:8080";
var clientKey = Environment.GetEnvironmentVariable("FLAGSMITH_CLIENT_KEY") ?? "";
var port = Environment.GetEnvironmentVariable("PORT") is { Length: > 0 } p ? p : "3005";
var template = File.ReadAllText(Environment.GetEnvironmentVariable("PAGE_TEMPLATE") is { Length: > 0 } t ? t : "../shared/page.html");

// Point OpenFeature at OpenSmith. The Flagsmith client-side key goes in the standard Bearer header.
// A short timeout: if OpenSmith is down, the page falls back to code defaults quickly.
var options = new OfrepOptions(opensmithUrl)
{
    Timeout = TimeSpan.FromSeconds(2),
    Headers = new Dictionary<string, string> { ["Authorization"] = $"Bearer {clientKey}" },
};
await Api.Instance.SetProviderAsync(new OfrepProvider(options));
var flags = Api.Instance.GetClient("shop-dotnet");
var http = new HttpClient { Timeout = TimeSpan.FromSeconds(5) };

var builder = WebApplication.CreateBuilder(args);
builder.WebHost.UseUrls($"http://0.0.0.0:{port}");
builder.Logging.SetMinimumLevel(LogLevel.Warning);
var app = builder.Build();

app.MapGet("/health", () => Results.Json(new { status = "ok", language = Language }));

app.MapGet("/api/flags", async (HttpContext ctx) =>
{
    var (user, country) = Visitor(ctx.Request);
    return Results.Json(await ReadFlags(user, country));
});

app.MapPost("/buy", async (HttpContext ctx) =>
{
    var (user, country) = Visitor(ctx.Request);
    var message = await TrackPurchase(user, 49) ? "Thanks! Your purchase was recorded for the experiment." : "Not recorded";
    SetUser(ctx.Response, user);
    return Results.Content(Page(user, country, await ReadFlags(user, country), message), "text/html; charset=utf-8");
});

app.MapGet("/", async (HttpContext ctx) =>
{
    var (user, country) = Visitor(ctx.Request);
    SetUser(ctx.Response, user);
    return Results.Content(Page(user, country, await ReadFlags(user, country), ""), "text/html; charset=utf-8");
});

Console.WriteLine($"shop-dotnet on :{port}, flags from {opensmithUrl}");
await app.RunAsync();

// Every flag the shop uses, each a standard OpenFeature call with a code default.
async Task<ShopFlags> ReadFlags(string user, string country)
{
    var context = EvaluationContext.Builder().SetTargetingKey(user).Set("country", country).Build();
    var uiDefault = new Value(new Structure(new Dictionary<string, Value>
    {
        ["accent"] = new Value("#111827"),
        ["showReviews"] = new Value(false),
        ["maxItems"] = new Value(4),
    }));
    // All six in parallel, so a slow or unreachable OpenSmith costs one timeout, not six.
    var cta = flags.GetStringDetailsAsync("checkout_cta", "blue", context);
    var free = flags.GetBooleanValueAsync("free_shipping_banner", false, context);
    var discount = flags.GetDoubleValueAsync("discount_percent", 0, context);
    var ui = flags.GetObjectValueAsync("ui_config", uiDefault, context);
    var notice = flags.GetStringValueAsync("maintenance_notice", "", context);
    var legacy = flags.GetBooleanValueAsync("legacy_search", false, context);
    await Task.WhenAll(cta, free, discount, ui, notice, legacy);
    var details = await cta;
    return new ShopFlags(
        Language,
        user,
        details.Value,
        details.Variant,
        details.FlagMetadata?.GetBool("inExperiment") ?? false,
        await free,
        await discount,
        ToPlain((await ui).AsStructure is { } s ? new Value(s) : uiDefault) as Dictionary<string, object?> ?? new(),
        await notice,
        await legacy);
}

// OFREP has no tracking endpoint, so conversions go to OpenSmith's small /track extension.
async Task<bool> TrackPurchase(string user, double amount)
{
    try
    {
        var request = new HttpRequestMessage(HttpMethod.Post, $"{opensmithUrl}/opensmith/v1/track")
        {
            Content = new StringContent(
                JsonSerializer.Serialize(new { @event = "purchase", targetingKey = user, value = amount }),
                Encoding.UTF8,
                "application/json"),
        };
        request.Headers.TryAddWithoutValidation("Authorization", $"Bearer {clientKey}");
        using var response = await http.SendAsync(request);
        return response.StatusCode == HttpStatusCode.Accepted;
    }
    catch (Exception error)
    {
        Console.WriteLine($"track failed: {error.Message}");
        return false;
    }
}

string Page(string user, string country, ShopFlags f, string message)
{
    const double price = 49.0;
    // Whole cents, half-cent rounded up, the same formula in every shop.
    var off = Math.Min(100.0, Math.Max(0.0, f.DiscountPercent)); // a discount outside 0-100% from remote config is clamped
    var cents = (long)Math.Floor(price * 100 * (100 - off) / 100 + 0.5);
    var final = $"{cents / 100}.{cents % 100:D2}";
    static string E(string s) => WebUtility.HtmlEncode(s);
    // The accent goes inside a <style> block, where HTML escaping does not help: accept only a hex colour.
    var accent = f.Ui.TryGetValue("accent", out var a) && a is string text && Regex.IsMatch(text, "^#[0-9a-fA-F]{3,8}$")
        ? text
        : "#111827";
    var discount = f.DiscountPercent.ToString("R", CultureInfo.InvariantCulture);
    var values = new Dictionary<string, string>
    {
        ["LANGUAGE"] = Language,
        ["ACCENT"] = accent,
        ["BUTTON"] = f.CheckoutCta == "green" ? "#16a34a" : "#2563eb",
        ["BANNER"] = f.FreeShipping ? "<div class=\"banner\">Free shipping on every order today</div>" : "",
        ["NOTICE"] = f.Notice != "" ? $"<div class=\"notice\">{E(f.Notice)}</div>" : "",
        ["PRICE"] = "$" + final,
        ["WAS"] = f.DiscountPercent != 0 ? $"<span class=\"was\">${price.ToString("F2", CultureInfo.InvariantCulture)}</span>" : "",
        ["DISCOUNT_LINE"] = f.DiscountPercent != 0 ? $"<div>{discount}% off for you</div>" : "",
        ["BUY_ACTION"] = $"/buy?user={Uri.EscapeDataString(user)}&country={Uri.EscapeDataString(country)}",
        ["MESSAGE"] = message != "" ? $"<div class=\"msg\">{E(message)}</div>" : "",
        ["USER"] = E(user),
        ["COUNTRY"] = E(country == "" ? "-" : country),
        ["CTA"] = E(f.CheckoutCta),
        ["VARIANT"] = E(string.IsNullOrEmpty(f.Variant) ? "-" : f.Variant),
        ["IN_EXPERIMENT"] = f.InExperiment ? ", in experiment" : "",
        ["FREE_SHIPPING"] = f.FreeShipping ? "true" : "false",
        ["DISCOUNT"] = discount,
        ["UI"] = "accent " + accent, // only the field the shop uses
        ["NOTICE_VALUE"] = E(f.Notice == "" ? "(code default: empty)" : f.Notice),
    };
    return Regex.Replace(template, "{{([A-Z_]+)}}", m => values.GetValueOrDefault(m.Groups[1].Value, ""));
}

static (string User, string Country) Visitor(HttpRequest request)
{
    var user = request.Query["user"].ToString();
    if (user == "")
    {
        user = CookieUser(request.Headers.Cookie.ToString()) ?? "";
    }
    if (user == "")
    {
        user = "visitor-" + Convert.ToHexString(RandomNumberGenerator.GetBytes(4)).ToLowerInvariant();
    }
    return (user, request.Query["country"].ToString());
}

// Cookies are shared across localhost ports, so this reads the header by hand, as the other shops do:
// one malformed cookie must not hide the others, and a malformed shop_user means a new visitor.
static string? CookieUser(string header)
{
    foreach (var part in header.Split(';'))
    {
        var pair = part.Trim();
        var eq = pair.IndexOf('=');
        if (eq > 0 && pair[..eq] == "shop_user")
        {
            return StrictPercentDecode(pair[(eq + 1)..]);
        }
    }
    return null;
}

// Percent-decoding that fails on a bad escape or bad UTF-8, like Go's url.PathUnescape plus a UTF-8 check.
static string? StrictPercentDecode(string raw)
{
    var bytes = new List<byte>();
    for (var i = 0; i < raw.Length; i++)
    {
        if (raw[i] != '%')
        {
            bytes.AddRange(Encoding.UTF8.GetBytes(raw[i].ToString()));
            continue;
        }
        if (i + 2 >= raw.Length || !Uri.IsHexDigit(raw[i + 1]) || !Uri.IsHexDigit(raw[i + 2])
            || !byte.TryParse(raw.AsSpan(i + 1, 2), NumberStyles.AllowHexSpecifier, null, out var b))
        {
            return null;
        }
        bytes.Add(b);
        i += 2;
    }
    try
    {
        return new UTF8Encoding(false, true).GetString(bytes.ToArray());
    }
    catch (DecoderFallbackException)
    {
        return null;
    }
}

static void SetUser(HttpResponse response, string user) =>
    // Escaped with %20 for a space (not +), so every shop decodes the shared cookie alike.
    response.Headers.Append("Set-Cookie", $"shop_user={Uri.EscapeDataString(user)}; Path=/; SameSite=Lax");

// An OpenFeature object value as plain .NET values, so it serialises to the same JSON as in the other shops.
static object? ToPlain(Value value) => value switch
{
    { IsNull: true } => null,
    { IsBoolean: true } => value.AsBoolean,
    { IsNumber: true } => value.AsDouble,
    { IsString: true } => value.AsString,
    { IsList: true } => value.AsList!.Select(ToPlain).ToList(),
    { IsStructure: true } => value.AsStructure!.ToDictionary(kv => kv.Key, kv => ToPlain(kv.Value)),
    _ => null,
};

record ShopFlags(
    [property: System.Text.Json.Serialization.JsonPropertyName("language")] string Language,
    [property: System.Text.Json.Serialization.JsonPropertyName("user")] string User,
    [property: System.Text.Json.Serialization.JsonPropertyName("checkoutCta")] string CheckoutCta,
    [property: System.Text.Json.Serialization.JsonPropertyName("variant")] string? Variant,
    [property: System.Text.Json.Serialization.JsonPropertyName("inExperiment")] bool InExperiment,
    [property: System.Text.Json.Serialization.JsonPropertyName("freeShipping")] bool FreeShipping,
    [property: System.Text.Json.Serialization.JsonPropertyName("discountPercent")] double DiscountPercent,
    [property: System.Text.Json.Serialization.JsonPropertyName("ui")] Dictionary<string, object?> Ui,
    [property: System.Text.Json.Serialization.JsonPropertyName("notice")] string Notice,
    [property: System.Text.Json.Serialization.JsonPropertyName("legacySearch")] bool LegacySearch);
