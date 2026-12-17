# Test Steps

Open PowerShell in the project folder (`pack-intelx`).

## Folders

- `test-files/` has the sample request.
- `results/` is where you put result screenshots.
- `n8n-workflow-screenshots/` is where you put n8n screenshots.

## 1. Start the app

```
docker compose up -d
```

Open `http://localhost:8001/health`. It should say `"ok"`.

## 2. Get your key

Run this once. It makes new keys, so any older keys stop working.

```
docker compose exec -T backend python -c "
from sqlalchemy import select
from backend.app.database import _get_session_factory
from backend.app.models import Customer
from backend.app.security import generate_api_key, hash_api_key
with _get_session_factory()() as db:
    for name in ('Customer A', 'Customer B'):
        c = db.scalar(select(Customer).where(Customer.name == name))
        raw = generate_api_key()
        c.api_key_hash = hash_api_key(raw)
        db.commit()
        print(name, raw)
"
```

Copy the `Customer A` key and save it:

```
$keyA = "PASTE_CUSTOMER_A_KEY"
```

## 3. Connect your Gmail (only once)

```
$r = Invoke-RestMethod -Uri http://localhost:8001/api/v1/email/oauth/start -Headers @{Authorization="Bearer $keyA"}
$r.authorization_url
```

Open the link in Chrome. Sign in with the Gmail account you want to send from. Tick every permission.

Check it worked:

```
Invoke-RestMethod -Uri http://localhost:8001/api/v1/email/connection -Headers @{Authorization="Bearer $keyA"}
```

`connected` should be `True`.

## 4. Send a request

```
$res = Invoke-RestMethod -Uri http://localhost:8001/api/v1/analyses -Method Post -Headers @{Authorization="Bearer $keyA"} -ContentType "application/json" -InFile demo\test-files\customer-a-request.json
$res.id
```

Save the ID it shows.

## 5. Wait for the result

```
for ($i = 0; $i -lt 30; $i++) {
  $s = Invoke-RestMethod -Uri "http://localhost:8001/api/v1/analyses/$($res.id)" -Headers @{Authorization="Bearer $keyA"}
  Write-Output "$($s.analysis_status) $($s.analysis_error)"
  if ($s.analysis_status -in @("completed", "failed")) { break }
  Start-Sleep -Seconds 10
}
```

- `completed` means it worked. Go to step 6.
- `failed` with a 503 message means Google is busy. Wait a few minutes and go back to step 4.

## 6. Send the email

Replace `YOUR_EMAIL` with the address that should receive the report. It must be different from the Gmail account you connected in step 3.

```
Invoke-RestMethod -Uri "http://localhost:8001/api/v1/analyses/$($res.id)/deliver" -Method Post -Headers @{Authorization="Bearer $keyA"} -ContentType "application/json" -Body '{"recipient_email": "YOUR_EMAIL"}'
```

`email_delivery_status` should say `sent`.

## 7. Check the email

Open the inbox of the address you used in step 6. Find the email from the connected Gmail account. Check spam too.


