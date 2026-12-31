# Publishing your own copy on GitHub

This project is already public at [sachiyacodes/retailpulse](https://github.com/sachiyacodes/retailpulse). These steps are for putting your own copy online.

1. Run the demo and the checks in the [README](../README.md). Read the [verification report](verification.md) and keep its caveats.
2. Review the files before uploading. `.gitignore` excludes raw and processed datasets, credentials, caches and PBIX files.
3. Create an empty GitHub repository, then point your clone at it, replacing `YOUR-NAME`:

   ```bash
   git remote set-url origin https://github.com/YOUR-NAME/retailpulse.git
   git push -u origin main
   ```

4. Check the Actions tab. The included dashboard screenshots use synthetic data.

Do not commit `.env`, passwords, raw customer files or generated data you have not reviewed. The code is MIT licensed; the datasets have their own terms.
