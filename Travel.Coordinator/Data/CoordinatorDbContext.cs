using Microsoft.EntityFrameworkCore;
using Travel.Coordinator.Models;

namespace Travel.Coordinator.Data;

public sealed class CoordinatorDbContext(DbContextOptions<CoordinatorDbContext> options)
    : DbContext(options)
{
    public DbSet<TravelTransaction> Transactions => Set<TravelTransaction>();
    public DbSet<TransactionLog> TransactionLogs => Set<TransactionLog>();

    protected override void OnModelCreating(ModelBuilder modelBuilder)
    {
        var transaction = modelBuilder.Entity<TravelTransaction>();
        transaction.HasKey(x => x.Id);
        transaction.Property(x => x.Status).HasConversion<string>();
        transaction.HasIndex(x => new { x.Status, x.NextRetryAtUtc });
        transaction.HasIndex(x => new { x.Status, x.ExpiresAtUtc });

        var log = modelBuilder.Entity<TransactionLog>();
        log.HasKey(x => x.Id);
        log.HasIndex(x => x.TransactionId);
    }
}
