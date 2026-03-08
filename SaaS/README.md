# 🚀 Deploy Flask App as a SaaS Product

<br>

## 🚀 Deploy Flask App as a SaaS Product (Local Setup + Run)

This section explains how to run and validate your **Flask SaaS application locally** before deploying it behind **Nginx**. ✅  
> 📁 **Note:** All HTML templates are stored in: `/Local/templates`

---

### ✅ Prerequisites

- 🐍 Ensure **Python** is installed:

```bash
python --version
```
---

### 🧩 Virtual Environment (Recommended)

A Python **virtual environment** creates an ***isolated workspace for project dependencies***, so installed packages don’t affect other projects.

What happens when you create a venv?

- ✅ A folder called `venv` is created inside the project
- ✅ Python packages installed via `pip` are stored only inside this environment
- ✅ Keeps your system Python clean and avoids dependency conflicts

#### 1) Create a Virtual Environment
```bash
python -m venv venv
```

#### 2) Activate the Environment
**Windows**
```bash
venv\Scripts\activate
```

**Linux / macOS**
```bash
source venv/bin/activate
```

---

### ▶️ Install Dependencies

Inside the activated environment, install the required libraries:

```bash
pip install flask flask_sqlalchemy flask_login flask_bcrypt python-dotenv boto3 psycopg2-binary
```

> 📝 `psycopg2-binary` is used for **PostgreSQL** connectivity.

---

### ▶️ Run the Project Locally

```bash
python app.py
```

---

## 💻🧪 Test Locally First (Checklist)

Use the following structure as a reference for verifying your local environment:

```
Deploy "Flask App" locally
│
├── ✅ Ensure Python is installed
│   └── python --version
│
├── 📁 Templates/
│   ├── index.html     ---→  Deploy Page (Send repo for deploying)
│   ├── dashboard.html ---→  Manage Deployments
│   ├── landing.html   ---→  Marketing page
│   ├── login.html
│   └── signup.html
│
├── 🧩 Create Virtual Environment (venv):
|   |   ### (Isolate Dependencies, avoid conflict, each project has its libraries)
│   ├── cd Local
│   ├── python -m venv venv
│   ├── Activate:
│   │   ├── Windows: venv\Scripts\activate
│   │   └── Linux/macOS: source venv/bin/activate
│   │
│   └── Run project: python app.py
│
├── 🐍 app.py
|     - Responsible for:
|   |    - Authentication, Database, Deployment pipeline, AWS integration
|   |
│   ├── pip install flask flask_sqlalchemy flask_login flask_bcrypt python-dotenv boto3 psycopg2-binary
│   └── python app.py
│
└── 🗃️ instance/    (Created automatically for local DB use)
    └── database.db  (PostgreSQL)
```

![Steps to run](./Local/assets/Steps-to-run.png)
![Output](./Local/assets/Output-Local.png)

---