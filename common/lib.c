/*
 * Minimal freestanding C library shared by the VMM and the FreeRTOS guest.
 */
#include "lib.h"

void *memset (void *d, int c, size_t n)
{
    unsigned char *p = d;
    while (n--)
        *p++ = (unsigned char)c;
    return d;
}

void *memcpy (void *d, void const *s, size_t n)
{
    unsigned char *p = d;
    unsigned char const *q = s;
    while (n--)
        *p++ = *q++;
    return d;
}

void *memmove (void *d, void const *s, size_t n)
{
    unsigned char *p = d;
    unsigned char const *q = s;
    if (p < q)
        while (n--)
            *p++ = *q++;
    else
        while (n--)
            p[n] = q[n];
    return d;
}

int memcmp (void const *a, void const *b, size_t n)
{
    unsigned char const *p = a, *q = b;
    for (; n--; p++, q++)
        if (*p != *q)
            return *p - *q;
    return 0;
}

size_t strlen (char const *s)
{
    size_t n = 0;
    while (s[n])
        n++;
    return n;
}

static int emit_num (lib_putc_t out, void *ctx, unsigned long long v, unsigned base, int upper,
                     int neg, int width, int zero, int left)
{
    char buf[24];
    char const *dig = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    int n = 0, cnt = 0;

    do {
        buf[n++] = dig[v % base];
        v /= base;
    } while (v);

    int len = n + neg;
    if (neg && zero)
        out (ctx, '-'), cnt++;
    if (!left)
        for (; width > len; width--, cnt++)
            out (ctx, zero ? '0' : ' ');
    if (neg && !zero)
        out (ctx, '-'), cnt++;
    while (n)
        out (ctx, buf[--n]), cnt++;
    if (left)
        for (; width > len; width--, cnt++)
            out (ctx, ' ');
    return cnt;
}

int lib_vformat (lib_putc_t out, void *ctx, char const *f, va_list ap)
{
    int cnt = 0;

    for (; *f; f++) {

        if (*f != '%') {
            out (ctx, *f);
            cnt++;
            continue;
        }

        int zero = 0, left = 0, alt = 0, width = 0, lng = 0;

        for (f++; *f == '0' || *f == '-' || *f == '#'; f++)
            *f == '0' ? (zero = 1) : *f == '-' ? (left = 1) : (alt = 1);
        for (; *f >= '0' && *f <= '9'; f++)
            width = width * 10 + (*f - '0');
        for (; *f == 'l' || *f == 'z'; f++)
            lng++;
        if (left)
            zero = 0;

        switch (*f) {

            case 'c':
                out (ctx, (char)va_arg (ap, int));
                cnt++;
                break;

            case 's': {
                char const *s = va_arg (ap, char const *);
                if (!s)
                    s = "(null)";
                int l = (int)strlen (s);
                if (!left)
                    for (; width > l; width--, cnt++)
                        out (ctx, ' ');
                for (; *s; s++, cnt++)
                    out (ctx, *s);
                for (; width > l; width--, cnt++)
                    out (ctx, ' ');
                break;
            }

            case 'd': case 'i': {
                long long v = lng ? va_arg (ap, long long) : va_arg (ap, int);
                unsigned long long u = v < 0 ? 0ULL - (unsigned long long)v : (unsigned long long)v;
                cnt += emit_num (out, ctx, u, 10, 0, v < 0, width, zero, left);
                break;
            }

            case 'u': case 'x': case 'X': {
                unsigned long long v = lng ? va_arg (ap, unsigned long long) : va_arg (ap, unsigned);
                if (alt && *f != 'u') {
                    out (ctx, '0'); out (ctx, *f); cnt += 2;
                    width = width > 2 ? width - 2 : 0;
                }
                cnt += emit_num (out, ctx, v, *f == 'u' ? 10 : 16, *f == 'X', 0, width, zero, left);
                break;
            }

            case 'p':
                out (ctx, '0'); out (ctx, 'x'); cnt += 2;
                cnt += emit_num (out, ctx, (uintptr_t)va_arg (ap, void *), 16, 0, 0, width, zero, left);
                break;

            case '%':
                out (ctx, '%');
                cnt++;
                break;

            case '\0':
                return cnt;

            default:
                out (ctx, '%'); out (ctx, *f); cnt += 2;
                break;
        }
    }

    return cnt;
}

struct sbuf { char *p; size_t left; };

static void sbuf_putc (void *ctx, char c)
{
    struct sbuf *b = ctx;
    if (b->left > 1) {
        *b->p++ = c;
        b->left--;
    }
}

int lib_vsnprintf (char *buf, size_t len, char const *fmt, va_list ap)
{
    struct sbuf b = { buf, len };
    int n = lib_vformat (sbuf_putc, &b, fmt, ap);
    if (len)
        *b.p = 0;
    return n;
}

int lib_snprintf (char *buf, size_t len, char const *fmt, ...)
{
    va_list ap;
    va_start (ap, fmt);
    int n = lib_vsnprintf (buf, len, fmt, ap);
    va_end (ap);
    return n;
}
