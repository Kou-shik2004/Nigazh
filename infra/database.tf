resource "aws_db_subnet_group" "main" {
  name       = "concert"
  subnet_ids = data.aws_subnets.default.ids
}

resource "aws_db_instance" "main" {
  identifier     = "concert"
  engine         = "postgres"
  engine_version = "18"
  instance_class = "db.t4g.micro"
  db_name        = "concert"
  username       = "concert_admin"
  # Write-only: never in the state (README, Passwords).
  password_wo         = var.db_master_password
  password_wo_version = var.db_master_password_version

  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true

  multi_az               = false
  publicly_accessible    = false
  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [aws_security_group.database.id]

  # 1 day: the free plan refuses more (C7). Point-in-time restore is on whenever backups are.
  backup_retention_period = 1
  # 20:30 UTC is 02:00 in India, outside any sale.
  backup_window              = "20:30-21:00"
  maintenance_window         = "sun:21:30-sun:22:00"
  auto_minor_version_upgrade = true

  deletion_protection       = true
  skip_final_snapshot       = false
  final_snapshot_identifier = "concert-final"
}
