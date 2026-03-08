"""
DeployFast - Production Flask Application
With PostgreSQL + User Authentication + User Isolation
"""

import os
import re
import json
import secrets
import tempfile
import shutil
import subprocess
import time
from datetime import datetime
from functools import wraps

from flask import Flask, render_template, request, jsonify, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_bcrypt import Bcrypt
from dotenv import load_dotenv
import boto3

# Load environment variables
load_dotenv()

# ========================================
# FLASK APP CONFIGURATION
# ========================================

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', secrets.token_hex(32))
# Testing for Production Environment - using PostgreSQL
# app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'postgresql://deployfast_user:DeployFast2025!SecurePass@localhost:5432/deployfast')

# Testing for Local Environment - using PostgreSQL
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///database.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_recycle': 300,
    'pool_pre_ping': True,
}

# Initialize extensions
db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Please log in to access this page.'

# ========================================
# AWS CONFIGURATION
# ========================================

AWS_REGION = os.environ.get('AWS_REGION', 'us-east-1')
S3_BUCKET_NAME = os.environ.get('S3_BUCKET_NAME', 'devops-deploy-artifacts-fr-saas')
CODEBUILD_PROJECT = os.environ.get('CODEBUILD_PROJECT', 'DevOps-Deploy-CodeBuilder')
LAMBDA_FUNCTION_NAME = os.environ.get('LAMBDA_FUNCTION_NAME', 'DeployFast-Deployer')
LAUNCH_TEMPLATE_ID = os.environ.get('LAUNCH_TEMPLATE_ID', 'lt-046e6e85369f05a3c')

# AWS Clients (uses IAM Role - no credentials needed!)
s3 = boto3.client('s3', region_name=AWS_REGION)
ec2 = boto3.client('ec2', region_name=AWS_REGION)
codebuild = boto3.client('codebuild', region_name=AWS_REGION)
lambda_client = boto3.client('lambda', region_name=AWS_REGION)

# ========================================
# DATABASE MODELS
# ========================================

class User(UserMixin, db.Model):
    """User model - stores account information"""
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(100))
    plan = db.Column(db.String(20), default='free')  # free, pro, business
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime)

    # Relationship: User has many deployments
    deployments = db.relationship('Deployment', backref='user', lazy='dynamic', cascade='all, delete-orphan')

    def set_password(self, password):
        """Hash and store password"""
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

    def check_password(self, password):
        """Verify password"""
        return bcrypt.check_password_hash(self.password_hash, password)

    def get_deployment_count(self):
        """Count active deployments"""
        return self.deployments.filter(Deployment.status == 'live').count()

    def can_deploy(self):
        """Check if user can create more deployments based on plan"""
        limits = {'free': 2, 'pro': 10, 'business': 100}
        return self.get_deployment_count() < limits.get(self.plan, 2)

    def get_plan_limit(self):
        """Get deployment limit for user's plan"""
        limits = {'free': 2, 'pro': 10, 'business': 100}
        return limits.get(self.plan, 2)

# ==================================================
# Deployment model - stores deployment information
# ==================================================

class Deployment(db.Model):
    """Deployment model - stores deployment information"""
    __tablename__ = 'deployments'

    id = db.Column(db.Integer, primary_key=True)
    deployment_id = db.Column(db.String(50), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    github_url = db.Column(db.String(500), nullable=False)
    subdomain = db.Column(db.String(100), nullable=False)
    ec2_instance_id = db.Column(db.String(50))
    ec2_public_ip = db.Column(db.String(50))
    status = db.Column(db.String(20), default='starting')
    error_message = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        """Convert to dictionary for JSON response"""
        return {
            'deployment_id': self.deployment_id,
            'github_url': self.github_url,
            'subdomain': self.subdomain,
            'ec2_instance_id': self.ec2_instance_id,
            'ec2_public_ip': self.ec2_public_ip,
            'status': self.status,
            'url': f"http://{self.ec2_public_ip}" if self.ec2_public_ip else None,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }


@login_manager.user_loader
def load_user(user_id):
    """Load user by ID for Flask-Login"""
    return User.query.get(int(user_id))


# ========================================
# HELPER FUNCTIONS
# ========================================

def validate_github_url(url):
    """Validate GitHub repository URL"""
    pattern = r'^https://github\.com/[\w-]+/[\w.-]+/?$'
    return re.match(pattern, url.strip()) is not None


def validate_email(email):
    """Validate email format"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email.strip()) is not None


def generate_deployment_id():
    """Generate unique deployment ID"""
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    return f"deploy-{timestamp}-{secrets.token_hex(4)}"


def generate_subdomain(github_url):
    """Generate subdomain from repo name"""
    repo_name = github_url.rstrip('/').split('/')[-1]
    clean_name = re.sub(r'[^a-zA-Z0-9-]', '-', repo_name).lower()
    return f"{clean_name}-{secrets.token_hex(3)}"


# ===========================================================================================
# Deployment Functions (Pipeline Steps)
# When user put [github url] and click deploy, these functions will be called in sequence:
# ===========================================================================================

def create_ec2_instance(deployment_id):
    """Create EC2 instance from Launch Template"""
    print(f"[{deployment_id}] Creating EC2...")
    response = ec2.run_instances(
        LaunchTemplate={'LaunchTemplateId': LAUNCH_TEMPLATE_ID, 'Version': '$Latest'},
        MinCount=1, MaxCount=1,
        TagSpecifications=[{
            'ResourceType': 'instance',
            'Tags': [
                {'Key': 'Name', 'Value': f'DeployFast-{deployment_id}'},
                {'Key': 'DeploymentId', 'Value': deployment_id},
                {'Key': 'ManagedBy', 'Value': 'DeployFast'}
            ]
        }]
    )
    instance_id = response['Instances'][0]['InstanceId']

    # Wait for running state
    waiter = ec2.get_waiter('instance_running')
    waiter.wait(InstanceIds=[instance_id])

    # ========== ADD THESE 3 LINES ==========
    # Allocate and assign Elastic IP
    eip = ec2.allocate_address(Domain='vpc')
    ec2.associate_address(InstanceId=instance_id, AllocationId=eip['AllocationId'])
    public_ip = eip['PublicIp']
    # =======================================

    # Wait for user data script
    print(f"[{deployment_id}] Waiting 90s for EC2 setup...")
    time.sleep(90)

    return {'instance_id': instance_id, 'public_ip': public_ip}


def upload_to_s3(github_url, deployment_id):
    """Clone repo and upload to S3"""
    print(f"[{deployment_id}] Uploading to S3...")

    temp_dir = tempfile.mkdtemp()
    try:
        repo_path = os.path.join(temp_dir, "repo")
        subprocess.run(["git", "clone", "--depth", "1", github_url, repo_path],
                      check=True, capture_output=True, timeout=300)

        zip_path = shutil.make_archive(os.path.join(temp_dir, "source"), 'zip', repo_path)
        s3_key = f"deployments/{deployment_id}/source.zip"

        with open(zip_path, 'rb') as f:
            s3.upload_fileobj(f, S3_BUCKET_NAME, s3_key)

        return s3_key
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def run_codebuild(deployment_id, s3_source_key):
    """Start CodeBuild job"""
    print(f"[{deployment_id}] Starting CodeBuild...")

    response = codebuild.start_build(
        projectName=CODEBUILD_PROJECT,
        sourceTypeOverride='S3',
        sourceLocationOverride=f"{S3_BUCKET_NAME}/{s3_source_key}",
        artifactsOverride={
            'type': 'S3',
            'location': S3_BUCKET_NAME,
            'path': f"deployments/{deployment_id}",
            'name': 'output',
            'packaging': 'ZIP',
            'namespaceType': 'NONE',
            'overrideArtifactName': True
        },
        environmentVariablesOverride=[
            {'name': 'DEPLOYMENT_ID', 'value': deployment_id, 'type': 'PLAINTEXT'}
        ]
    )
    return response['build']['id']


def wait_for_codebuild(deployment_id, build_id, timeout=600):
    """Wait for CodeBuild to complete"""
    print(f"[{deployment_id}] Waiting for CodeBuild...")

    start_time = time.time()
    while time.time() - start_time < timeout:
        response = codebuild.batch_get_builds(ids=[build_id])
        status = response['builds'][0]['buildStatus']

        if status == 'SUCCEEDED':
            return True
        elif status in ['FAILED', 'FAULT', 'STOPPED', 'TIMED_OUT']:
            return False

        time.sleep(15)
    return False


def invoke_lambda(deployment_id):
    """Invoke Lambda for CodeDeploy"""
    print(f"[{deployment_id}] Invoking Lambda...")

    payload = {
        'deployment_id': deployment_id,
        's3_bucket': S3_BUCKET_NAME,
        's3_key': f"deployments/{deployment_id}/output"
    }

    response = lambda_client.invoke(
        FunctionName=LAMBDA_FUNCTION_NAME,
        InvocationType='RequestResponse',
        Payload=json.dumps(payload)
    )

    result = json.loads(response['Payload'].read().decode())
    return result.get('statusCode') == 200


def terminate_ec2(instance_id):
    """Terminate EC2 instance and release its Elastic IP"""
    print(f"[TERMINATE] Terminating EC2: {instance_id}")

    # Find Elastic IP attached to this instance
    try:
        addresses = ec2.describe_addresses(
            Filters=[{'Name': 'instance-id', 'Values': [instance_id]}]
        )

        for address in addresses.get('Addresses', []):
            allocation_id = address['AllocationId']
            public_ip = address['PublicIp']

            # Release the Elastic IP
            print(f"[TERMINATE] Releasing Elastic IP: {public_ip}")
            ec2.release_address(AllocationId=allocation_id)
            print(f"[TERMINATE] Elastic IP released!")

    except Exception as e:
        print(f"[TERMINATE] Warning releasing IP: {e}")

    # Terminate the EC2 instance
    ec2.terminate_instances(InstanceIds=[instance_id])
    print(f"[TERMINATE] EC2 terminated!")

# ========================================
# AUTH ROUTES
# ========================================

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    """User registration"""
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        name = request.form.get('name', '').strip()

        # Validation
        if not email or not password:
            flash('Email and password are required', 'error')
            return render_template('signup.html')

        if not validate_email(email):
            flash('Invalid email format', 'error')
            return render_template('signup.html')

        if len(password) < 8:
            flash('Password must be at least 8 characters', 'error')
            return render_template('signup.html')

        if User.query.filter_by(email=email).first():
            flash('Email already registered', 'error')
            return render_template('signup.html')

        # Create user
        user = User(email=email, name=name)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        login_user(user)
        flash('Account created successfully!', 'success')
        return redirect(url_for('dashboard'))

    return render_template('signup.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    """User login"""
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        user = User.query.filter_by(email=email).first()

        if user and user.check_password(password):
            user.last_login = datetime.utcnow()
            db.session.commit()
            login_user(user)

            next_page = request.args.get('next')
            return redirect(next_page if next_page else url_for('dashboard'))

        flash('Invalid email or password', 'error')

    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    """User logout"""
    logout_user()
    flash('You have been logged out', 'info')
    return redirect(url_for('index'))


# ========================================
# MAIN ROUTES
# ========================================

@app.route('/')
def index():
    """Landing page"""
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    return render_template('landing.html')


@app.route('/dashboard')
@login_required
def dashboard():
    """User dashboard - shows ONLY their deployments"""
    # USER ISOLATION: Filter by current user's ID
    deployments = Deployment.query.filter_by(user_id=current_user.id)\
                                   .order_by(Deployment.created_at.desc()).all()
    return render_template('dashboard.html', deployments=deployments)


@app.route('/deploy', methods=['POST'])
@login_required
def deploy():
    """Create new deployment"""
    deployment = None

    try:
        data = request.get_json()
        github_url = data.get('github_url', '').strip()

        # Validate
        if not github_url or not validate_github_url(github_url):
            return jsonify({'success': False, 'error': 'Invalid GitHub URL'}), 400

        # Check plan limit
        if not current_user.can_deploy():
            return jsonify({
                'success': False,
                'error': f'Deployment limit reached ({current_user.get_plan_limit()} for {current_user.plan} plan). Upgrade to deploy more!'
            }), 403

        # Generate IDs
        deployment_id = generate_deployment_id()
        subdomain = generate_subdomain(github_url)

        # Create database record (linked to current user!)
        deployment = Deployment(
            deployment_id=deployment_id,
            user_id=current_user.id,  # USER ISOLATION: Link to current user
            github_url=github_url,
            subdomain=subdomain,
            status='creating_ec2'
        )
        db.session.add(deployment)
        db.session.commit()

        # Step 1: Create EC2
        ec2_info = create_ec2_instance(deployment_id)
        deployment.ec2_instance_id = ec2_info['instance_id']
        deployment.ec2_public_ip = ec2_info['public_ip']
        deployment.status = 'uploading'
        db.session.commit()

        # Step 2: Upload to S3
        s3_key = upload_to_s3(github_url, deployment_id)
        deployment.status = 'building'
        db.session.commit()

        # Step 3: CodeBuild
        build_id = run_codebuild(deployment_id, s3_key)
        if not wait_for_codebuild(deployment_id, build_id):
            deployment.status = 'build_failed'
            deployment.error_message = 'CodeBuild failed'
            db.session.commit()
            return jsonify({'success': False, 'error': 'Build failed'}), 500

        # Step 4: CodeDeploy via Lambda
        deployment.status = 'deploying'
        db.session.commit()

        if not invoke_lambda(deployment_id):
            deployment.status = 'deploy_failed'
            deployment.error_message = 'CodeDeploy failed'
            db.session.commit()
            return jsonify({'success': False, 'error': 'Deploy failed'}), 500

        # Success!
        deployment.status = 'live'
        db.session.commit()

        return jsonify({
            'success': True,
            'deployment_id': deployment_id,
            'subdomain': subdomain,
            'url': f"http://{ec2_info['public_ip']}",
            'ec2_instance_id': ec2_info['instance_id'],
            'ec2_public_ip': ec2_info['public_ip']
        })

    except Exception as e:
        print(f"Deploy error: {e}")
        if deployment:
            deployment.status = 'failed'
            deployment.error_message = str(e)
            db.session.commit()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/deployments', methods=['GET'])
@login_required
def list_deployments():
    """List user's deployments - USER ISOLATION"""
    # Only return current user's deployments!
    deployments = Deployment.query.filter_by(user_id=current_user.id)\
                                   .order_by(Deployment.created_at.desc()).all()
    return jsonify({
        'success': True,
        'count': len(deployments),
        'deployments': [d.to_dict() for d in deployments]
    })


@app.route('/deployments/<deployment_id>', methods=['DELETE'])
@login_required
def delete_deployment(deployment_id):
    """Delete deployment - with ownership check"""
    # USER ISOLATION: Only allow deleting own deployments
    deployment = Deployment.query.filter_by(
        deployment_id=deployment_id,
        user_id=current_user.id  # Must belong to current user!
    ).first()

    if not deployment:
        return jsonify({'success': False, 'error': 'Deployment not found'}), 404

    try:
        # Terminate EC2
        if deployment.ec2_instance_id:
            terminate_ec2(deployment.ec2_instance_id)

        deployment.status = 'terminated'
        db.session.commit()

        return jsonify({'success': True, 'message': 'Deployment deleted!'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/health')
def health():
    """Health check endpoint"""
    return jsonify({'status': 'healthy', 'timestamp': datetime.utcnow().isoformat()})


# ========================================
# CREATE TABLES ON STARTUP
# ========================================

with app.app_context():
    db.create_all()


# ========================================
# RUN
# ========================================

if __name__ == '__main__':
    print("=" * 60)
    print("DEPLOYFAST - Production Server")
    print("=" * 60)
    app.run(host='0.0.0.0', port=5000, debug=False)