CREATE DATABASE IF NOT EXISTS alphonce_market
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE alphonce_market;

CREATE TABLE IF NOT EXISTS listings (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  title VARCHAR(120) NOT NULL,
  category VARCHAR(20) NOT NULL,
  seller_name VARCHAR(100) NOT NULL,
  phone VARCHAR(15) NOT NULL,
  price DECIMAL(15, 2) NOT NULL,
  location VARCHAR(120) NOT NULL,
  description TEXT NOT NULL,
  image_filename VARCHAR(80) NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  INDEX idx_listings_category_created (category, created_at),
  INDEX idx_listings_active_created (is_active, created_at),
  CONSTRAINT chk_listings_category
    CHECK (category IN ('kompyuta', 'magari', 'urembo', 'vito')),
  CONSTRAINT chk_listings_price
    CHECK (price > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS admin_users (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  username VARCHAR(50) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_admin_users_username (username)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS seller_users (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  username VARCHAR(50) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  display_name VARCHAR(100) NOT NULL,
  phone VARCHAR(15) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_seller_users_username (username)
) ENGINE=InnoDB;
