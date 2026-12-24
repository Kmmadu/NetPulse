#!/usr/bin/env python3
"""
User Authentication Module
NetPulse Network Monitoring System
"""

import hashlib
import re
import secrets
import sqlite3
from typing import Optional, Dict
import os


class UserAuth:
    """Simple user authentication with hashed passwords"""
    
    def __init__(self, db_path: str = "data/monitor.db"):
        self.db_path = db_path
        self._init_tables()
    
    def _init_tables(self):
        """Initialize user tables"""
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    alert_email TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                
                CREATE TABLE IF NOT EXISTS user_devices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    device_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    ip_address TEXT NOT NULL,
                    device_group TEXT DEFAULT 'Default',
                    retry_count INTEGER DEFAULT 2,
                    max_latency_ms REAL DEFAULT 200.0,
                    packet_loss_threshold REAL DEFAULT 10.0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    UNIQUE(user_id, device_id)
                );
                
                CREATE TABLE IF NOT EXISTS user_groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    group_name TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    UNIQUE(user_id, group_name)
                );
            """)
    
    def _sync_to_devices_table(self, device_id: str, name: str, ip_address: str):
        """Sync device to the main devices table (for foreign key constraints)"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                # Ensure status column exists
                cursor.execute("PRAGMA table_info(devices)")
                columns = [col[1] for col in cursor.fetchall()]
                if 'status' not in columns:
                    cursor.execute("ALTER TABLE devices ADD COLUMN status TEXT DEFAULT 'UNKNOWN'")
                
                # Insert or update device
                cursor.execute("""
                    INSERT INTO devices (device_id, name, ip_address, status, updated_at)
                    VALUES (?, ?, ?, 'UNKNOWN', CURRENT_TIMESTAMP)
                    ON CONFLICT(device_id) DO UPDATE SET
                        name = excluded.name,
                        ip_address = excluded.ip_address,
                        updated_at = excluded.updated_at
                """, (device_id, name, ip_address))
        except Exception as e:
            print(f"⚠️ Failed to sync device to devices table: {e}")
    
    def _hash_password(self, password: str) -> str:
        """Hash password with salt"""
        salt = secrets.token_hex(16)
        return salt + ":" + hashlib.sha256((salt + password).encode()).hexdigest()
    
    def _verify_password(self, password: str, password_hash: str) -> bool:
        """Verify password against hash"""
        salt, hash_value = password_hash.split(":")
        return hash_value == hashlib.sha256((salt + password).encode()).hexdigest()
    
    def register(self, username: str, email: str, password: str) -> Optional[int]:
        """Register a new user"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)",
                    (username, email, self._hash_password(password))
                )
                user_id = cursor.lastrowid
                
                # Create default group
                cursor.execute(
                    "INSERT INTO user_groups (user_id, group_name) VALUES (?, ?)",
                    (user_id, "Default")
                )
                
                return user_id
        except sqlite3.IntegrityError:
            return None
    
    def login(self, username: str, password: str) -> Optional[Dict]:
        """Login user"""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM users WHERE username = ? OR email = ?",
                (username, username)
            )
            user = cursor.fetchone()
            
            if user and self._verify_password(password, user['password_hash']):
                return dict(user)
            return None
    
    def update_alert_email(self, user_id: int, alert_email: str) -> bool:
        """Update user's alert email"""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET alert_email = ? WHERE id = ?",
                (alert_email, user_id)
            )
            return cursor.rowcount > 0
    
    def get_user_devices(self, user_id: int) -> list:
        """Get all devices for a user"""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM user_devices WHERE user_id = ? ORDER BY device_group, name",
                (user_id,)
            )
            devices = [dict(row) for row in cursor.fetchall()]
            
            # Ensure all devices are synced to devices table
            for device in devices:
                self._sync_to_devices_table(
                    device['device_id'],
                    device['name'],
                    device['ip_address']
                )
            
            return devices
    
    def get_user_groups(self, user_id: int) -> list:
        """Get all groups for a user"""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT group_name FROM user_groups WHERE user_id = ? ORDER BY group_name",
                (user_id,)
            )
            return [row[0] for row in cursor.fetchall()]
    
    def add_user_device(self, user_id: int, name: str, ip: str, group: str = "Default") -> Optional[str]:
        """Add device for user"""
        # Unique across all users; the readable part is only for logs
        slug = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_') or 'device'
        device_id = f"{slug}_{secrets.token_hex(4)}"
        
        with sqlite3.connect(self.db_path) as conn:
            if conn.execute(
                "SELECT 1 FROM user_devices WHERE user_id = ? AND lower(name) = lower(?)",
                (user_id, name)
            ).fetchone():
                return None
        
        # Check if group exists, create if not
        groups = self.get_user_groups(user_id)
        if group not in groups:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO user_groups (user_id, group_name) VALUES (?, ?)",
                    (user_id, group)
                )
        
        # Add device
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO user_devices (user_id, device_id, name, ip_address, device_group)
                    VALUES (?, ?, ?, ?, ?)
                """, (user_id, device_id, name, ip, group))
            
            # Sync to devices table
            self._sync_to_devices_table(device_id, name, ip)
            
            return device_id
        except sqlite3.IntegrityError:
            return None
    
    def update_user_device(self, user_id: int, device_id: str, name: str = None, ip: str = None, group: str = None) -> bool:
        """Update user device"""
        updates = []
        values = []
        
        # Get current device info first
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name, ip_address FROM user_devices WHERE user_id = ? AND device_id = ?",
                (user_id, device_id)
            )
            current = cursor.fetchone()
            current_name = current['name'] if current else None
            current_ip = current['ip_address'] if current else None
        
        if name:
            updates.append("name = ?")
            values.append(name)
        if ip:
            updates.append("ip_address = ?")
            values.append(ip)
        if group:
            updates.append("device_group = ?")
            values.append(group)
        
        if not updates:
            return False
        
        values.append(user_id)
        values.append(device_id)
        
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(f"""
                UPDATE user_devices 
                SET {', '.join(updates)} 
                WHERE user_id = ? AND device_id = ?
            """, values)
            success = cursor.rowcount > 0
        
        if success:
            # Sync updated info to devices table
            final_name = name if name else current_name
            final_ip = ip if ip else current_ip
            if final_name and final_ip:
                self._sync_to_devices_table(device_id, final_name, final_ip)
        
        return success
    
    def delete_user_device(self, user_id: int, device_id: str) -> bool:
        """Delete user device"""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM user_devices WHERE user_id = ? AND device_id = ?",
                (user_id, device_id)
            )
            return cursor.rowcount > 0
    
    def get_user_by_id(self, user_id: int) -> Optional[Dict]:
        """Get user by ID"""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT id, username, email, alert_email FROM users WHERE id = ?", (user_id,))
            row = cursor.fetchone()
            return dict(row) if row else None