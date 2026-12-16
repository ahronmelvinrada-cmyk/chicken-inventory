# Chicken Inventory Management System

Flask + PostgreSQL inventory para sa katay na manok na ibinebenta gamit ang mga truck. Ready i-deploy sa Render.

## Takbo ng system
Planta → **Truck 1 / Truck 2** → Customer. May sariling stock ang bawat truck.

- Ang stock galing planta ay diretso sa truck (**Stock → Stock in**).
- Pwedeng ilipat ang stock mula sa isang truck papunta sa isa pa (**Stock → Transfer**).
- Bawat **staff** ay naka-assign sa isang truck. Ang benta niya ay kusang kinukuha sa truck niya, at siya lang ang nakakakita ng sarili niyang mga benta.
- Ang **admin** ay may access sa lahat: lahat ng truck, lahat ng staff, at ang mga report.

## Features
- **Products** – buong manok na may type (FCB, FCC, Good), parts, adidas at laman loob. Admin ang nagse-set ng presyo at reorder level. Makikita ang stock kada truck.
- **Stock** – stock in galing planta o supplier, transfer sa pagitan ng truck, at remove stock (sira, trimming, own use). Naka-record kung sino ang gumawa.
- **Sales** – maraming item sa isang benta, kusang lumalabas ang presyo, at hinaharang ang sobrang benta (base sa stock ng truck).
- **Customers** – may sariling record ang bawat customer (pangalan, phone, address). Makikita sa pahina niya ang lahat ng nabili niya, kung ano ang madalas niyang bilhin, at kung sino ang nagbenta. Pwedeng magdagdag ng bagong customer mismo sa Sales page.
- **Reports (admin)** – benta at tubo ng bawat staff, bawat truck, at top customers, may date range.
- **Dashboard** – admin: lahat ng benta, benta kada staff at kada truck, low stock. Staff: sarili niyang benta at ang stock sa truck niya.
- **Users & trucks (admin)** – gumawa ng admin o staff, i-assign o ilipat ang staff sa truck, magdagdag o mag-rename ng truck.

Ang profit ay base sa *average cost*: kapag may nilagay kang total cost sa Stock in, kinukuwenta ang average cost ng produkto at yun ang ibinabawas sa presyo ng benta.

## Run locally
```bash
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```
Buksan ang http://localhost:5000. Default login: `admin` / `admin12345`. Palitan agad sa **Account** page.
Gumagamit ng SQLite kapag walang `DATABASE_URL`.

## Deploy sa Render
1. I-push ang folder na ito sa GitHub repo.
2. Sa Render: **New → Blueprint**, piliin ang repo. Babasahin nito ang `render.yaml` at gagawa ng web service at Postgres database.
3. Pagkatapos ng deploy, buksan ang web service → **Environment** at kopyahin ang `ADMIN_PASSWORD` (auto-generated). Yun ang password ng `admin` account.
4. Mag-login, palitan ang password sa **Account**, tapos pumunta sa **Users & trucks** para gumawa ng staff at i-assign sila sa truck.

**Mahalaga:** kung nag-deploy ka na ng mas lumang bersyon ng app na ito, bago ang istruktura ng database. Gumawa ng bagong Postgres database (o burahin ang luma) bago mag-deploy, kung hindi ay hihinto ang app at magpapakita ng paliwanag sa log.

### Environment variables
| Name | Gamit |
|---|---|
| `DATABASE_URL` | Postgres connection (kusang nilalagay ng Render) |
| `SECRET_KEY` | Para sa sessions (auto-generated) |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | Para sa unang admin, nalilikha lang kapag walang user pa |
| `TIMEZONE` | Default `Asia/Manila` |

### Paalala sa Render free plan
- Natutulog ang free web service kapag walang gumagamit, kaya medyo mabagal ang unang load.
- May expiration ang free Postgres ng Render. I-check ang kasalukuyang terms nila at mag-upgrade o mag-backup kung totoong data na ang laman.
