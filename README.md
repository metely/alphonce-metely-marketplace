# Soko la Metely Chimbo

Tovuti ya soko inayowaunganisha wanunuzi na wauzaji wa kompyuta, magari,
bidhaa za urembo, na vito vya thamani. Wanunuzi wanaweza kutafuta matangazo
na kuwasiliana na muuzaji kupitia WhatsApp. Wauzaji wanaweza kuchapisha
matangazo yanayohifadhiwa kwenye SQLite na kusawazishwa kwenye MySQL.

## Mahitaji

- Python 3.10 au mpya zaidi
- SQLite (imejumuishwa kwenye Python)
- MySQL Server 8.0 au mpya zaidi kwa nakala ya ziada

## Kuanzisha kwenye Windows

Fungua PowerShell kwenye folda hii:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

SQLite ndiyo hifadhi kuu ya tovuti. Faili yake itatengenezwa kwenye
`database/alphonce_market.sqlite3`. Tovuti inaweza kuhifadhi na kuonyesha
matangazo hata MySQL ikiwa haijawashwa. MySQL ni nakala ya ziada inayosawazishwa
moja kwa moja inapopatikana; mabadiliko ambayo hayajasawazishwa hukaa kwenye
SQLite outbox.

Matangazo yanaweza kuwa na picha moja ya hiari (JPEG, PNG au WebP, hadi MB 5).
Picha huthibitishwa, hupunguzwa ukubwa na kuhifadhiwa kama WebP kwenye
`static/uploads/`; hifadhi nakala za folda hiyo pamoja na database. SQLite
huongeza safu mpya ya jina la picha kiotomatiki.

Hariri `.env` na uweke nenosiri sahihi la MySQL pamoja na `SECRET_KEY` ya
kibinafsi. Tengeneza `SECRET_KEY` kwa kutumia:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Nakili thamani iliyochapishwa kwenye `SECRET_KEY` ndani ya `.env`. Ikiwa
MySQL Server inapatikana, ingiza `schema.sql` ili kutengeneza database
`alphonce_market` na majedwali ya nakala ya matangazo pamoja na admin:

```powershell
Get-Content -Raw .\schema.sql | mysql -u root -p
```

Tumia database mpya au tupu ya `alphonce_market` kwa nakala ya MySQL.
SQLite ndiyo hifadhi kuu; data iliyokuwepo tayari kwenye MySQL haitaletwa
kwenye SQLite moja kwa moja.

Ikiwa MySQL ilitengenezwa kwa schema ya zamani, ongeza safu hii mara moja kabla
ya kusawazisha matangazo mapya:

```sql
ALTER TABLE listings ADD COLUMN image_filename VARCHAR(80) NULL;
```

MySQL huhifadhi jina la faili pekee; picha zenyewe hubaki kwenye folda
`static/uploads/` ya kompyuta inayoendesha tovuti.

Tengeneza akaunti ya admin. Weka username unayotaka badala ya `admin`;
programu itakuomba password mara mbili bila kuionyesha kwenye skrini. Akaunti
itahifadhiwa SQLite na kuongezwa kwenye foleni ya MySQL ikiwa MySQL haipatikani:

```powershell
python create_admin.py admin
```

Password lazima iwe na angalau herufi 12. Itahifadhiwa kama hash kwenye
database, si kama maandishi ya kawaida. Hakuna username/password chaguomsingi
iliyowekwa kwenye programu. Ingia kwenye `http://127.0.0.1:5000/admin/login`
baada ya kuanzisha tovuti. Dashboard inaonyesha idadi ya mabadiliko yanayosubiri
kusawazishwa kwenye MySQL.

MySQL ikishawashwa au ikipatikana tena, rudia usawazishaji wa mabadiliko
yaliyosubiri kwa kutumia:

```powershell
python sync_mysql.py
```

Anzisha tovuti:

```powershell
python -m waitress --listen=127.0.0.1:5000 app:app
```

Fungua `http://127.0.0.1:5000` kwenye kivinjari. Waitress hutumika badala ya
seva ya majaribio ya Flask.

### Kiungo cha muda cha intaneti

Kwa majaribio ya muda, sakinisha `cloudflared` kisha, wakati Waitress inaendelea
kukimbia, fungua dirisha jingine la PowerShell na tumia:

```powershell
cloudflared tunnel --url http://127.0.0.1:5000
```

Tumia tu kiungo cha HTTPS kinachoonyeshwa na amri hiyo. Kiungo cha Quick Tunnel
ni cha muda, kinaweza kubadilika, na kinaweza kufikiwa na yeyote anayekijua.
Trafiki hupitia Cloudflare; usiweke taarifa nyeti kwenye tovuti. Kusimamisha
Quick Tunnel huzima ufikiaji wa umma.

Usichapishe `.env` au kuweka nenosiri la database kwenye msimbo.

## Kurasa

- `/` — ukurasa wa mwanzo na aina za bidhaa
- `/qr.png` — QR code ya anwani inayotumika sasa, kwa kuonyesha au kupakua
- `/wanunuzi` — kutafuta na kuvinjari matangazo
- `/jiandikishe-muuzaji` — kuunda akaunti ya muuzaji
- `/ingia-muuzaji` — kuingia kama muuzaji
- `/wauzaji` — fomu ya tangazo (inafunguliwa kwa muuzaji aliyesajiliwa tu)
- `/mteja/jisajili` — usajili wa mteja na msimbo wa muamala wa Tigo Pesa
- `/mteja/ingia` — kuingia na kuona hali ya idhini ya mteja
- `/admin/login` — kuingia kwa admin
- `/admin` — dashboard ya kukagua matangazo baada ya kuingia
- `database/alphonce_market.sqlite3` — SQLite kuu na foleni ya usawazishaji

Wateja hulipa TSh 10,000 kupitia Tigo Pesa kwenda 0713958020 na kuingiza
msimbo wa muamala wakati wa kujisajili. Admin hukagua msimbo dhidi ya muamala
halisi kwenye akaunti ya Tigo Pesa kabla ya kuidhinisha mteja kwenye dashboard.
Mteja anaweza kuona hali ya usajili na kutuma msimbo uliosahihishwa akisubiri;
huduma za ununuzi hufunguliwa baada ya idhini pekee. Mfumo hauhakiki malipo
kiotomatiki kupitia API.

QR code kwenye ukurasa wa mwanzo hutengenezwa kwa anwani inayotumika wakati
inaombwa. Kwa Quick Tunnel, itafuata kiungo kipya kila tunnel inapoanzishwa;
QR code iliyopakuliwa au kuchapishwa awali haitasasishwa yenyewe.

## Picha

Picha za mfano zilizopo kwenye ukurasa wa mwanzo ni picha za bidhaa kutoka
Unsplash. Hazionyeshi bidhaa halisi zinazouzwa kwenye soko. Picha zimehifadhiwa
ndani ya mradi ili tovuti isihitaji kupakua picha kila inapofunguliwa.

- Kompyuta: [Unsplash](https://images.unsplash.com/photo-1496181133206-80ce9b88a853)
- Gari: [Unsplash](https://images.unsplash.com/photo-1503376780353-7e6692767b70)
- Urembo: [Unsplash](https://images.unsplash.com/photo-1608248543803-ba4f8c70ae0b)
- Vito: [Unsplash](https://images.unsplash.com/photo-1515562141207-7a88fb7ce338)
- Masharti ya leseni: [Unsplash License](https://unsplash.com/license)

Mfumo huu ni katalogi ya matangazo, si mfumo wa malipo. Wanunuzi na wauzaji
wanakamilisha mawasiliano na miamala wao wenyewe. Kabla ya kuitumia kwenye
intaneti kwa umma, ongeza akaunti na uthibitishaji wa wauzaji, ukaguzi wa
matangazo, ulinzi wa faragha, HTTPS, na utaratibu wa kuripoti udanganyifu.
Weka `SECRET_KEY` ya kipekee, linda nenosiri la MySQL, na tumia HTTPS kabla ya
kuweka dashboard ya admin kwenye seva inayopatikana kwa umma. Ukiwa nyuma ya
HTTPS, weka `SESSION_COOKIE_SECURE=true` kwenye `.env`.

## Vipimo

```powershell
python -m unittest discover -s tests -v
```

## PythonAnywhere: usakinishaji wa bure

1. Fungua ukurasa wa [PythonAnywhere Beginner](https://www.pythonanywhere.com/pricing/)
   na fungua akaunti bila malipo.
2. Fungua **Files** na weka faili za mradi katika
   `/home/<username>/alphonce_metely_marketplace`.
3. Fungua **Consoles > Bash** kisha sakini utegemezi:

```bash
cd ~/alphonce_metely_marketplace
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -c "import app; app.initialize_sqlite_database()"
python create_admin.py admin
```

4. Fungua **Web > Add a new web app**, chagua Python 3 na Flask, kisha
   weka source path na virtualenv.
5. Weka WSGI application kwa kutumia `pythonanywhere_wsgi.py` kama mwongozo.
6. Weka `SESSION_COOKIE_SECURE=false` kwenye tovuti ya HTTP ya PythonAnywhere
   bila HTTPS; PythonAnywhere ni HTTPS kwa domain yake, kwa hivyo `true`
   inaweza kutumika ikiwa tovuti imewekwa kama HTTPS pekee.
7. Reload app. Tovuti ya bure itakuwa
   `https://<username>.pythonanywhere.com`.

PythonAnywhere Beginner imeundwa kwa majaribio na inaweza kuwa na kikomo cha
CPU, faili na uptime. SQLite na picha za `static/uploads/` zinabaki kwenye
diski ya akaunti, lakini haipaswi kutumika kama hifadhi ya kudumu kwa data
nyeti bila backup za mara kwa mara.
