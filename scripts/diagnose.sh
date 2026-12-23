#!/bin/bash

# Checks the admin side of the cost alerts and prints what is wrong.
# Read-only, except the optional WATI test message (SEND_TEST=yes).
# USAGE:: bash scripts/diagnose.sh <whatsapp-number> [days(optional default to 3)]
# WATI test:: SEND_TEST=yes bash scripts/diagnose.sh 919876543210

PHONE=$1
DAYS=${2:-3}
REGION="us-east-1"
FUNCTION="joindevops-prod-cost-alert-handler"
LOG_GROUP="/aws/lambda/$FUNCTION"
TOKEN_PARAM="/joindevops/prod/cost-alerts/wati-api-key"
CONFIG_PARAM="/joindevops/prod/cost-alerts/config"
TABLE="joindevops-prod-cost-alerts"
export MSYS_NO_PATHCONV=1 # Git Bash on Windows: stop it turning /joindevops/... into C:/...

R="\e[31m"
G="\e[32m"
Y="\e[33m"
N="\e[0m"

if [ -z "$PHONE" ]; then
    echo "ERROR:: Missing parameters"
    echo "USAGE:: $0 <whatsapp-number e.g. 919876543210> [days(optional default to 3)]"
    exit 1
fi

ok(){
    echo -e "  $G OK $N $1"
}

bad(){
    echo -e "  $R PROBLEM $N $1"
}

warn(){
    echo -e "  $Y CHECK $N $1"
}

echo -e "\n== 1. AWS login"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>&1)
if [ $? -ne 0 ]; then
    bad "AWS CLI is not logged in: $ACCOUNT"
    exit 1
fi
ok "account $ACCOUNT"

echo -e "\n== 2. Lambda settings"
ENV_JSON=$(aws lambda get-function-configuration --function-name $FUNCTION --region $REGION --query 'Environment.Variables' --output json 2>&1)
if [ $? -ne 0 ]; then
    bad "Lambda $FUNCTION not found in $REGION. Did terraform apply run in us-east-1? $ENV_JSON"
    exit 1
fi
echo "$ENV_JSON" | grep -E 'DRY_RUN|WATI_API|TEMPLATE_|ADMIN_PHONE' | sed 's/^/    /'
if echo "$ENV_JSON" | grep -q '"DRY_RUN": "true"'; then
    bad "DRY_RUN is true: nothing is sent to WATI. Run: terraform apply -var dry_run=false"
else
    ok "DRY_RUN is off"
fi
ENDPOINT=$(echo "$ENV_JSON" | grep '"WATI_API_ENDPOINT"' | sed 's/.*: "\(.*\)".*/\1/')
API_VERSION=$(echo "$ENV_JSON" | grep '"WATI_API_VERSION"' | sed 's/.*: "\(.*\)".*/\1/')
WELCOME=$(echo "$ENV_JSON" | grep '"TEMPLATE_WELCOME"' | sed 's/.*: "\(.*\)".*/\1/')
if echo "$ENDPOINT" | grep -qE '/api/|/$'; then
    bad "WATI_API_ENDPOINT should be only https://live-mt-server.wati.io/<tenant-id>, no /api/... and no trailing /"
fi
if [ -z "$API_VERSION" ]; then
    warn "WATI_API_VERSION missing: this Lambda runs older code. Pull main and run terraform apply"
fi

echo -e "\n== 3. WATI token in SSM"
TOKEN=$(aws ssm get-parameter --name $TOKEN_PARAM --with-decryption --region $REGION --query Parameter.Value --output text 2>&1)
if [ $? -ne 0 ]; then
    bad "cannot read $TOKEN_PARAM: $TOKEN"
    TOKEN=""
elif [ "$TOKEN" == "CHANGE_ME" ]; then
    bad "token is still CHANGE_ME. Save it (README step 4)"
    TOKEN=""
else
    ok "token is set (${#TOKEN} characters, starts with ${TOKEN:0:5}...)"
    if [[ "$TOKEN" == wati_* ]]; then
        warn "token starts with wati_ (new style API token). If WATI answers 401/403 below, try v3: terraform apply -var wati_api_version=v3"
    fi
fi

echo -e "\n== 4. Endpoint members push to"
API_ID=$(aws apigatewayv2 get-apis --region $REGION --query "Items[?Name=='joindevops-prod-cost-alerts'].ApiId" --output text)
if [ -z "$API_ID" ]; then
    bad "API Gateway joindevops-prod-cost-alerts not found in $REGION"
else
    ok "webhook https://$API_ID.execute-api.$REGION.amazonaws.com/sns"
    echo "    In the member account, SNS > Subscriptions > Endpoint must be exactly this URL."
fi

echo -e "\n== 5. Lambda results for the last $DAYS day(s)"
START=$(( ($(date +%s) - DAYS*86400) * 1000 ))
LINES=$(aws logs filter-log-events --log-group-name $LOG_GROUP --region $REGION --start-time $START \
    --filter-pattern '?result ?WATI ?DRY_RUN ?rejected ?signature ?confirmed ?ERROR ?Traceback ?Task' \
    --query 'events[].message' --output text 2>&1)
if [ -z "$LINES" ]; then
    bad "no log lines at all: the Lambda was never called. Check step 4 against the member's subscription"
else
    echo "$LINES" | tr '\t' '\n' | grep -v '^\s*$' | tail -40 | sed 's/^/    /'
    echo "$LINES" | grep -q "$PHONE" || warn "no log line mentions $PHONE"
fi

echo -e "\n== 6. Stored records for $PHONE"
aws dynamodb scan --table-name $TABLE --region $REGION \
    --filter-expression 'contains(pk, :p)' --expression-attribute-values "{\":p\":{\"S\":\"$PHONE\"}}" \
    --query 'Items[].[pk.S, account_id.S, msg_count.N]' --output text | sed 's/^/    /'
echo "    rate#...#welcome#<date> 1 = welcome already used today (also in DRY_RUN)."

echo -e "\n== 7. Batch limits"
aws ssm get-parameter --name $CONFIG_PARAM --region $REGION --query Parameter.Value --output text | sed 's/^/    /'

if [ "$SEND_TEST" == "yes" ] && [ -n "$TOKEN" ]; then
    echo -e "\n== 8. Direct WATI test (template $WELCOME to $PHONE)"
    BODY="{\"template_name\":\"$WELCOME\",\"broadcast_name\":\"diagnose_test\",\"parameters\":[{\"name\":\"account_id\",\"value\":\"$ACCOUNT\"},{\"name\":\"batch\",\"value\":\"TEST\"},{\"name\":\"daily_limit\",\"value\":\"\$1.00 per day\"}]"
    AUTH="$TOKEN"
    [[ "$AUTH" == Bearer* ]] || AUTH="Bearer $TOKEN"
    HOST=$(echo "$ENDPOINT" | sed 's|^\(https://[^/]*\).*|\1|')

    echo "  v1: $ENDPOINT/api/v1/sendTemplateMessage"
    curl -sS -w "\n    HTTP %{http_code}\n" -X POST "$ENDPOINT/api/v1/sendTemplateMessage?whatsappNumber=$PHONE" \
        -H "Authorization: $AUTH" -H "Content-Type: application/json" -d "$BODY}" | sed 's/^/    /'

    echo "  v3: $HOST/api/ext/v3/messageTemplates/send"
    curl -sS -w "\n    HTTP %{http_code}\n" -X POST "$HOST/api/ext/v3/messageTemplates/send" \
        -H "Authorization: $AUTH" -H "Content-Type: application/json" -d "$BODY,\"target\":\"$PHONE\"}" | sed 's/^/    /'
    echo "  The version that answers HTTP 200 without an error is the one to use (wati_api_version)."
    echo "  HTTP 200 only means WATI accepted it: check the contact's chat in WATI for delivery or failure."
fi

echo -e "\nDone. Paste this output to get help. It does not print the token."
