# Database actions

Use **Execute SQL statement** with a connection string to run one query. To share a temporary table or a transaction across statements, open a connection first and pass the same SQL connection variable to each statement.

[Microsoft Learn lists the Database actions](https://learn.microsoft.com/en-us/power-automate/desktop-flows/actions-reference/database). You can search, describe and [serialize](serialization.md) them in headless mode. Power Automate for desktop opens the connection when the flow runs. Install the provider on the machine that runs the flow.

## Reuse a connection

Pass the following request to `desktop_action_serialize`. Supply `Settings` from a trusted source in the flow. A literal connection string appears in the generated Robin and can expose credentials in the draft, clipboard or logs.

```json
{
  "actions": [
    {
      "action": "database.connect",
      "parameters": {
        "connection_type": "sql_server",
        "connection_string": { "var": "Settings" }
      },
      "outputs": { "connection": "Db" }
    },
    {
      "action": "database.execute_sql_statement",
      "parameters": {
        "connection": { "var": "Db" },
        "statement": "SELECT Id, Active FROM Customers ORDER BY Id"
      },
      "outputs": { "result": "Customers" }
    },
    {
      "action": "database.close",
      "parameters": { "connection": { "var": "Db" } }
    }
  ]
}
```

1. **Open SQL connection** returns a handle named `SQLConnection` by default. Bind `connection` to keep the handle for later actions.
2. **Execute SQL statement** defaults to **SQL connection variable**. Set `get_connection_by` to `connection` or omit it. Supply the handle in `connection`. Bind `result` to keep the data table, named `QueryResult` by default.
3. **Close SQL connection** takes the same handle and produces no variables. The materialized result remains available. Open a new connection before another statement uses that variable.

Arrange for cleanup on error as well as on success. If you start a transaction, commit or roll it back on the same connection before closing it. Check the provider's transaction support. A connection pool can reuse a physical session between inline calls. Don't depend on that behavior for session state or isolation.

## Choose a provider

For **Open SQL connection** and for an inline connection, supply `connection_string` and select `connection_type`.

| Connection type       | Value         | Connection settings                                                                                                                                                                                                                                                                                                    |
| --------------------- | ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| OLE DB/ODBC (default) | `ole_db_odbc` | Use a 64-bit OLE DB provider. For ODBC through the OLE DB bridge, use `Provider=MSDASQL;Extended Properties="DSN=Reporting;";` with a configured 64-bit DSN.                                                                                                                                                           |
| Microsoft SQL Server  | `sql_server`  | Use [SqlClient keywords](https://learn.microsoft.com/en-us/sql/connect/ado-net/connection-strings), for example `Server=db.example.com;Database=Sales;Integrated Security=True;Encrypt=True;`. Omit OLE DB and ODBC driver prefixes.                                                                                   |
| Oracle                | `oracle`      | Supply an Oracle connection string and `provider_library_path`, the local file path to a compatible, signed [Oracle.ManagedDataAccess.dll](https://docs.oracle.com/en/database/oracle/oracle-database/26/odpnt/installODPmd.html). The Instant Client directory and its ODBC driver serve a different connection type. |

**Build connection string** opens the OLE DB configuration dialog. **Test** checks a native connection from the Open action. These controls and the SQL editor's Copilot button don't add arguments to Robin.

## Run a single statement

Set `get_connection_by` to `connection_string`. Omit `connection`. This example uses OLE DB/ODBC and a flow variable containing the connection string.

```json
{
  "actions": {
    "action": "database.execute_sql_statement",
    "parameters": {
      "get_connection_by": "connection_string",
      "connection_string": { "var": "Settings" },
      "statement": "SELECT Id FROM Customers WHERE Name LIKE '%text%'",
      "timeout": 60
    },
    "outputs": { "result": "Matches" }
  }
}
```

The statement timeout defaults to 30 seconds. Supply a nonnegative integer, a direct variable reference or a read such as `{"expr":"Config.Timeout"}`. Check the provider's meaning for zero. Configure connection establishment separately in the connection string.

Enter literal SQL with normal JSON escaping. Keep single percent signs in `LIKE` patterns and modulo expressions. The serializer escapes them for Robin. A string containing `%Name%` stays literal. Use `{"var":"Query"}` for the entire statement or join literal parts with trusted variables explicitly.

```json
{
  "actions": {
    "action": "database.execute_sql_statement",
    "parameters": {
      "connection": { "var": "Db" },
      "statement": [
        "SELECT Id, Name, Price\nFROM Products\nWHERE CategoryId = ",
        { "expr": "CategoryId" },
        "\nAND Price <= ",
        { "expr": "Budget / Quantity" },
        "\nAND Name LIKE '%Product%'\nORDER BY Price DESC;"
      ]
    },
    "outputs": { "result": "Ids" }
  }
}
```

Use a nonzero `Quantity` and check that the decimal separator in the substituted value matches the SQL dialect. The same [text forms](expressions.md) work for the connection string and Oracle DLL path. Restrict identifiers to an allowlist and use a trusted path for executable libraries. Interpolation inserts text directly into SQL. These actions expose no bound parameter collection. For untrusted values, use an interface that binds parameters.

## Run a batch

Pass the entire block in `statement` to send one command. The serializer preserves line breaks, comments, semicolons and quoted text. It doesn't split the command or interpret SQL. The database and driver determine which statements can run together.

Use a batch when a SQL variable has to stay in scope. Use separate actions on the same open connection when you need a data table from each command or want to check an intermediate result. A SQL Server local variable such as `@Total` ends with its batch. A session temporary table can remain available to later actions on that connection.

This SQL Server example calculates a total and drops the temporary table after the query. Supply the block as the **SQL statement** of one action.

```sql
DECLARE @Total int;
CREATE TABLE #Products (Id int, Price decimal(10, 2));
INSERT INTO #Products VALUES (1, 100.00), (2, 200.00);
UPDATE #Products SET Price = Price * 1.10;
SELECT @Total = COUNT(*) FROM #Products;
SELECT @Total AS TotalProducts, SUM(Price) AS TotalPrice FROM #Products;
DROP TABLE #Products;
```

The table returned to the flow has one row with `TotalProducts` equal to 2 and `TotalPrice` equal to 330.00. The final `DROP` can run even though the action returns the preceding rowset. If the batch fails, check whether the temporary table still exists before retrying.

### Choose the result to return

With SQL Server through SqlClient, MSOLEDBSQL19 or ODBC Driver 18, the action returns the first rowset. An empty first rowset retains its columns. A row containing SQL `NULL` is still a row. Neither causes the action to advance to another result. Variable assignments and row counts before a query don't consume the result. `SET NOCOUNT ON` suppresses row-count messages but doesn't hide a `SELECT`.

The action exposes one data table and no **Next result** operation. A procedure can produce the first rowset even if the calling batch ends with a different query. To return output parameters and a return code together, use a procedure that doesn't emit an earlier rowset. For example, the following request assumes that `dbo.CountOrders` assigns `@Count` and returns a status code.

```json
{
  "actions": {
    "action": "database.execute_sql_statement",
    "parameters": {
      "connection": { "var": "Db" },
      "statement": "DECLARE @Count int, @Status int;\nEXEC @Status = dbo.CountOrders @Count = @Count OUTPUT;\nSELECT @Count AS OrderCount, @Status AS StatusCode;"
    },
    "outputs": { "result": "Summary" }
  }
}
```

If the procedure emits a rowset, change it to return the required values together or capture compatible rows in a table variable with [INSERT ... EXEC](https://learn.microsoft.com/en-us/sql/t-sql/statements/insert-transact-sql). Then select the captured rows and output variables in one query. Use a SQL function in a query when you want to compose its result with other columns.

### Handle a failure partway through

One command can execute several writes without making them atomic. A SQL Server statement after the first query can fail the action. An earlier write can remain committed, and some errors allow later statements to run. A timeout can also leave a partial change.

- Read the output only on the success path. If a handled error lets the flow continue, the output variable can still contain the previous query's table. Use **Get last error** before another action replaces the diagnostic.
- When changes must succeed together, use the database's transaction and error handling. For SQL Server, use [TRY...CATCH](https://learn.microsoft.com/en-us/sql/t-sql/language-elements/try-catch-transact-sql) to roll back an active transaction and propagate the error. Put the summary query after the commit when it represents committed work.
- Keep an open handle if a later action must resolve an unfinished transaction. A row read before `ROLLBACK` can describe a change that never becomes visible to another connection. Check persisted data before repeating a write.

### Check the provider and command syntax

Use the command syntax accepted by the driver. Leave out SQL Server tooling's [GO](https://learn.microsoft.com/en-us/sql/t-sql/language-elements/sql-server-utilities-statements-go), the MySQL client's `DELIMITER` directive and the standalone slash used by SQL*Plus. Keep semicolons required inside procedural blocks.

| Provider                                                     | How to send several operations                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| SQL Server through SqlClient, MSOLEDBSQL19 or ODBC Driver 18 | Send a T-SQL batch in one statement. Later writes can run after the first result, even when another query intervenes.                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Oracle Instant Client ODBC                                   | Use a single anonymous PL/SQL block for procedural work. Assign an OUT parameter to a local variable inside the block. Use a separate query to read stored values. Two standalone queries separated by a semicolon can fail with ORA-03405.                                                                                                                                                                                                                                                                                           |
| PostgreSQL Unicode ODBC                                      | Separate statements with semicolons. An empty first rowset retains its columns. Use a `DO` block for procedural work and a query for the result.                                                                                                                                                                                                                                                                                                                                                                                      |
| MySQL ODBC 26.7 and MariaDB ODBC 3.2                         | By default, send a single statement such as `CALL`. For trusted batches, set [MySQL MULTI_STATEMENTS](https://dev.mysql.com/doc/connector-odbc/en/connector-odbc-configuration-connection-parameters.html) to `1` or include bit 26 (`67108864`) in [MariaDB OPTION](https://mariadb.com/docs/connectors/mariadb-connector-odbc/mariadb-connector-odbc-guide) in the ODBC string. Both return the first rowset even when empty. Enabling multiple statements increases the risk of additional commands running through SQL injection. |
| Firebird ODBC                                                | Use `EXECUTE BLOCK` or a stored procedure. For rows, use a block with `RETURNS` and `SUSPEND`, or query a selectable procedure.                                                                                                                                                                                                                                                                                                                                                                                                       |
| SQLite3 ODBC and ACE 16 for Access or Excel                  | Use one statement per action. These providers can reject a second statement even when the first is a write.                                                                                                                                                                                                                                                                                                                                                                                                                           |

## Read QueryResult

Check `%QueryResult.RowsCount%` before reading `%QueryResult[0]['Active']%`. In **For each**, iterate over `%QueryResult%` and read `%CurrentItem['Active']%` from the current row. Use distinct aliases for expressions and joined columns. Providers can generate names such as `Column1` and append digits to duplicate names.

- A query with no matching rows can still return the selected columns. Use the row count to check for data.
- A command without a rowset can replace the previous result with a table that has no rows or columns. Use a separate output name to retain a previous result. There is no separate affected-row count binding.
- Query a view like a table. Select a scalar function with an alias or query a table-valued function in the provider's syntax. PostgreSQL can return an `INOUT` value as a column of `CALL`. For a PostgreSQL `refcursor`, fetch the rows on the same open connection before ending the transaction.
- To read changed rows, use a supported result clause such as SQL Server `OUTPUT` or PostgreSQL `RETURNING`. Check the committed state before retrying a failed write.

### Check the cell type

The SQL declaration alone doesn't determine how to compare a cell. In [Run .NET script](dotnet-script.md), a data table can have `System.Object` columns with different CLR types in each row. Check `row.IsNull(column)` first, then inspect `row[column].GetType()`. A database null can appear as `DBNull` inside the table and become a blank value when assigned to a flow variable. A blank passed back to a Dynamic script parameter can appear as `BlankValueObject`. Check for null before converting to text so that you can distinguish it from an empty string, zero or False.

| Source and provider                      | Source type                   | Flow value                                                               | How to use it                                                                                                |
| ---------------------------------------- | ----------------------------- | ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| SQL Server via SqlClient, OLE DB or ODBC | BIT                           | Boolean                                                                  | Compare the extracted cell to `True`.                                                                        |
| PostgreSQL via Unicode ODBC              | BOOLEAN                       | Text `1` or `0` with Bools as Char enabled, Boolean with `BoolsAsChar=0` | Check the [driver settings](https://odbc.postgresql.org/docs/configuration/) before writing an If condition. |
| MySQL and MariaDB via ODBC               | BOOLEAN or TINYINT(1), BIT(1) | Number for the integer types, Boolean for the bit field                  | Compare numeric flags to 1. Driver options can change the mapping.                                           |
| Firebird and SQLite via ODBC             | BOOLEAN                       | Boolean                                                                  | Check for blank before comparing. SQLite integer columns can return numbers instead.                         |
| Access and Excel via ACE                 | Yes/No or a Boolean cell      | Boolean                                                                  | Keep Excel column types consistent. Header and import settings affect type inference.                        |
| Oracle via ODBC                          | NUMBER(1)                     | Number                                                                   | Use explicit numeric flags when the driver doesn't distinguish both Boolean values.                          |

With Oracle Instant Client 23.26 through the OLE DB bridge, the driver can return True for both True and False, whether the query selects literals or stored values. This loss of distinction can occur before Power Automate receives the values. Project a number or text on the server before the driver reads the column. Use `CASE WHEN Active THEN 1 WHEN NOT Active THEN 0 ELSE NULL END` to keep unknown values separate from false.

Numeric fields can arrive as `Decimal`. Check large values and fractional precision before calculations. A timestamp can arrive as `DateTime` without its original offset. SQL Server `datetimeoffset` through SqlClient can retain the offset as `DateTimeOffset`. Select an explicit representation when the offset matters. PostgreSQL arrays, JSON and XML can arrive as text. Parse the value before accessing its members.

A SQL Server binary column or PostgreSQL `bytea` can become a list of values. A SQLite BLOB can arrive as text. Check the representation before passing data to a file action. For a list of byte values, validate the range, convert the elements to a `byte[]` in a script and wrap the array in a [BinaryObject](dotnet/binary-data.md) for **Convert binary data to file**.

## Troubleshoot a connection or result

- **The provider can't load.** Check the provider architecture and the account running the flow. For Oracle, check the assembly identity and strong name. A valid Windows publisher signature alone doesn't establish compatibility. If the native action rejects the library, configure an Oracle ODBC driver and select OLE DB/ODBC.
- **A file query fails.** Check permissions, file locks and the ACE provider. Use `[Data$]` for a worksheet or `[Data$A1:E4]` for a range. With `HDR=NO`, use generated names such as `F1` and include the first row as data. Mixed columns can return text with `IMEX=1`. Recalculate and save formulas before reading cached results. For writes, use a writable connection and check that the driver supports the operation. Read back the changed range before relying on the result.
- **A row contains an unexpected blank.** Compare the declared type with the stored value. For SQLite, select `typeof(column)` alongside the value. An ODBC driver can return a null for text in an integer column. Cast to a common type in the query when needed.
- **The connection is uninitialized.** Check that Open completed and the handle hasn't already been closed. After a statement error, verify the session and transaction state before continuing.
