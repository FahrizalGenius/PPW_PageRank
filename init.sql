CREATE DATABASE IF NOT EXISTS ppw_pagerank CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE ppw_pagerank;

CREATE TABLE IF NOT EXISTS crawl_sessions (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    start_url VARCHAR(2048) NOT NULL,
    max_pages INT NOT NULL DEFAULT 300,
    total_discovered INT DEFAULT 0,
    total_crawled INT DEFAULT 0,
    total_failed INT DEFAULT 0,
    status ENUM('pending', 'running', 'completed', 'failed', 'cancelled') DEFAULT 'pending',
    started_at DATETIME NULL,
    finished_at DATETIME NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pages (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id BIGINT NOT NULL,
    url VARCHAR(2048) NOT NULL,
    url_hash VARCHAR(64) NOT NULL,
    final_url VARCHAR(2048) NULL,
    domain VARCHAR(255) NOT NULL,
    title TEXT NULL,
    status_code INT NULL,
    content_type VARCHAR(255) NULL,
    depth INT DEFAULT 0,
    crawl_status ENUM('pending', 'success', 'failed', 'skipped') DEFAULT 'pending',
    error_message TEXT NULL,
    crawled_at DATETIME NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_pages_session FOREIGN KEY (session_id) REFERENCES crawl_sessions(id) ON DELETE CASCADE,
    INDEX idx_pages_session_hash (session_id, url_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS links (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id BIGINT NOT NULL,
    source_page_id BIGINT NOT NULL,
    target_url VARCHAR(2048) NOT NULL,
    target_url_hash VARCHAR(64) NOT NULL,
    target_page_id BIGINT NULL,
    anchor_text TEXT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_links_session FOREIGN KEY (session_id) REFERENCES crawl_sessions(id) ON DELETE CASCADE,
    CONSTRAINT fk_links_source FOREIGN KEY (source_page_id) REFERENCES pages(id) ON DELETE CASCADE,
    CONSTRAINT fk_links_target FOREIGN KEY (target_page_id) REFERENCES pages(id) ON DELETE SET NULL,
    INDEX idx_links_session_target_hash (session_id, target_url_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pagerank_results (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id BIGINT NOT NULL,
    page_id BIGINT NOT NULL,
    pagerank_score DOUBLE NOT NULL DEFAULT 0.0,
    ranking_position INT NULL,
    damping_factor DOUBLE DEFAULT 0.85,
    iterations INT NULL,
    calculated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_pr_session FOREIGN KEY (session_id) REFERENCES crawl_sessions(id) ON DELETE CASCADE,
    CONSTRAINT fk_pr_page FOREIGN KEY (page_id) REFERENCES pages(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS crawl_logs (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    session_id BIGINT NOT NULL,
    page_url VARCHAR(2048) NULL,
    log_level ENUM('INFO', 'WARNING', 'ERROR') DEFAULT 'INFO',
    message TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_logs_session FOREIGN KEY (session_id) REFERENCES crawl_sessions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
