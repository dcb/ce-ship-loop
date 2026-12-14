# jq program of `mine` (cost section): one transcript file in, one tab-separated
# row per assistant turn out: agent top model input cache_creation cache_read output context.
# A turn is one assistant message id; its usage is the largest seen for that id
# (the same message is written once per content block). Arguments: $agent $top $since.
def ts: if type == "string" and length >= 20 then (.[0:19] + "Z" | fromdateiso8601) else null end;
[inputs | fromjson? | select(type == "object" and .type == "assistant" and (.message.usage | type) == "object")
 | select((.timestamp | ts) as $t | $t == null or $t >= $since)
 | select((.message.model // "") != "<synthetic>")]
| group_by(.message.id // .uuid // "x")
| .[]
| (map(.message.usage) ) as $u
| [ $agent, $top, (map(.message.model // empty) | last // "unknown"),
    ($u | map(.input_tokens // 0) | max), ($u | map(.cache_creation_input_tokens // 0) | max),
    ($u | map(.cache_read_input_tokens // 0) | max), ($u | map(.output_tokens // 0) | max),
    (($u | map(.input_tokens // 0) | max) + ($u | map(.cache_creation_input_tokens // 0) | max) + ($u | map(.cache_read_input_tokens // 0) | max)) ]
| @tsv
